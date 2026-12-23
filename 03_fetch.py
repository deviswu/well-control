# -*- coding: utf-8 -*-
"""井漏工况数据下载器（v2 抗挂死版）：台账每条井漏记录 → 12 h 窗口（t−8h ~ t+4h）5 s 网格时序

目录：wells/<井号>/<YYYYmmdd_HHMM>/ {data.json, meta.json, parts/}
改进：
  · 参数分组（每组 12 个）→ 单条响应体积受控，避免大响应把网关拖死
  · timeout=(10s connect, 45s read)；失败立即记日志并重试；token 失效自动重取
  · 心跳线程每 20 s 打印在飞块数 / 完成数，便于发现挂死
  · 块级断点续取
用法：python 03_fetch.py [--workers 10] [--maxrec N] [--year 2026] [--pre 8 --post 4]
"""
import sys, os, json, time, argparse, threading, queue
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
sys.path.insert(0, RT)
import rt_hist_fetch as F

WELLS_DIR = os.path.join(HERE, "wells")
CHUNK_H = 2
PRE_H, POST_H = 8, 4
BUCKET_S = 5
GROUP = 12
PARAMS = (["PIT%d" % i for i in range(1, 15)] +
          ["PITTOT", "PIT_DRILL_DRILL", "GAINLOSSTOT", "DEPTH", "BITDEP", "BLOCKCOMP",
           "FLOWIN", "FLOWOUTPC", "OUTLETFLOW", "OUTLETDENSITY", "CASPR", "SPP",
           "STROKESUM", "PUMP1", "PUMP2", "PUMP3", "WOB", "ROP", "TGAS_OUT", "TORQUE"])
LOCK = threading.Lock()
WID = json.load(open(os.path.join(HERE, "wid_map.json"), encoding="utf-8"))
INFLIGHT = {}
RELOGIN = threading.Lock()


def log(m):
    with LOCK:
        print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), m), flush=True)


def rdir(well, t):
    d = datetime.strptime(t, "%Y-%m-%d %H:%M")
    return os.path.join(WELLS_DIR, well.replace("/", "_"), d.strftime("%Y%m%d_%H%M"))


def plan(pre, post):
    recs = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
    av = json.load(open(os.path.join(HERE, "availability.json"), encoding="utf-8"))
    seen, jobs = set(), []
    for r in recs:
        if not r["t"] or r["well"] not in WID or not av.get(r["well"], {}).get("any_ok"):
            continue
        k = (r["well"], r["t"][:13])
        if k in seen:
            continue
        seen.add(k)
        jobs.append((r["well"], r["t"]))
    jobs.sort(key=lambda x: (-int(x[1][:4]), x[1]))
    out, step = [], CHUNK_H * 3600000
    for w, t in jobs:
        d0 = datetime.strptime(t, "%Y-%m-%d %H:%M")
        a = int((d0 - timedelta(hours=pre)).timestamp() * 1000)
        b = int((d0 + timedelta(hours=post)).timestamp() * 1000)
        out.append((w, t, rdir(w, t), list(range(a, b, step))))
    return out


def ms2s(x):
    return datetime.fromtimestamp(x / 1000).strftime("%Y-%m-%d %H:%M")


def new_token(api):
    with RELOGIN:
        for _ in range(3):
            try:
                api.cli.get_token()
                api.tok = api.cli.token
                log("   token 已刷新")
                return
            except Exception as e:
                log("   token 刷新失败 %s" % str(e)[:60])
                time.sleep(3)


def series(api, wid, t0, t1, names, tag=""):
    px = {"http": api.proxy, "https": api.proxy} if api.proxy else {"http": None, "https": None}
    out = {}
    for i in range(0, len(names), GROUP):
        grp = names[i:i + GROUP]
        got = False
        for attempt in range(3):
            try:
                r = requests.get(api.base + "/drilling/drillDataByField",
                                 params={"wellId": wid, "startTime": t0, "endTime": t1,
                                         "paramNames": ",".join(grp)},
                                 headers={"Authorization": api.tok},
                                 proxies=px, timeout=(10, 45))
                j = r.json()
                data = j.get("data") or {}
                if not data and r.status_code != 200:
                    log("   状态 %s %s" % (r.status_code, str(j)[:80]))
                    new_token(api)
                    continue
                for k, arr in data.items():
                    pts = []
                    for it in (arr or []):
                        try:
                            pts.append((int(it.get("time")), float(it.get("value"))))
                        except Exception:
                            pass
                    if pts:
                        out.setdefault(k, []).extend(sorted(set(pts)))
                got = True
                break
            except Exception as e:
                if attempt == 2:
                    log("   ! 组失败 %s %s: %s" % (tag, grp[0], str(e)[:70]))
                time.sleep(1 + attempt)
        if not got:
            continue
    return out


def do_chunk(api, wid, c0, c1, path, tag=""):
    if os.path.exists(path):
        return 0
    INFLIGHT[tag] = time.time()
    d = series(api, wid, c0, c1, PARAMS, tag)
    INFLIGHT.pop(tag, None)
    tmp = path + ".tmp%d" % threading.get_ident()
    json.dump({k: [[int(t), float(v)] for t, v in pts] for k, pts in d.items()},
              open(tmp, "w", encoding="utf-8"))
    os.replace(tmp, path)
    return sum(len(v) for v in d.values())


def assemble(job, path):
    w, t, d, chunks = job
    step = BUCKET_S * 1000
    t0, t1 = chunks[0], chunks[-1] + CHUNK_H * 3600000
    n = (t1 - t0) // step + 1
    acc, nch = {}, 0
    pdir = os.path.join(path, "parts")
    for fn in sorted(os.listdir(pdir)):
        if not fn.endswith(".json"):
            continue
        nch += 1
        dd = json.load(open(os.path.join(pdir, fn), encoding="utf-8"))
        for k, pts in dd.items():
            acc.setdefault(k, []).extend((int(a), float(b)) for a, b in pts)
    cols = {}
    for k, pts in acc.items():
        pts.sort()
        col = [None] * n
        buf = {}
        for tt, v in pts:
            j = (tt - t0) // step
            if 0 <= j < n:
                buf.setdefault(j, []).append(v)
        for j, vs in buf.items():
            col[j] = round(sum(vs) / len(vs), 3)
        if any(v is not None for v in col):
            cols[k] = col
    json.dump(dict(well=w, wellId=WID[w], start=ms2s(t0), end=ms2s(t1), leak_t=t,
                   grid=[t0, step, n], data=cols),
              open(os.path.join(path, "data.json"), "w", encoding="utf-8"), ensure_ascii=False)
    return dict(well=w, leak_t=t, n_chunks=nch, n_grid=n, n_chan=len(cols),
                size_mb=round(os.path.getsize(os.path.join(path, "data.json")) / 1e6, 2),
                t0=ms2s(t0), t1=ms2s(t1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--maxrec", type=int, default=0)
    ap.add_argument("--year", default="")
    ap.add_argument("--pre", type=int, default=PRE_H)
    ap.add_argument("--post", type=int, default=POST_H)
    ap.add_argument("--assemble", type=int, default=1)
    a = ap.parse_args()
    jobs = plan(a.pre, a.post)
    if a.year:
        jobs = [j for j in jobs if j[1][:4] == a.year]
    if a.maxrec:
        jobs = jobs[:a.maxrec]
    todo = []
    for j in jobs:
        os.makedirs(os.path.join(j[2], "parts"), exist_ok=True)
        if not os.path.exists(os.path.join(j[2], "data.json")):
            todo.append(j)
    tot = sum(len(j[3]) for j in todo)
    log("记录 %d 条，待取 %d 条；参数 %d 个（每组 %d）；块 %d；并发 %d" % (
        len(jobs), len(todo), len(PARAMS), GROUP, tot, a.workers))
    api = F.Api()
    q = queue.Queue()
    for j in todo:
        for c in j[3]:
            if not os.path.exists(os.path.join(j[2], "parts", "%d.json" % c)):
                q.put((j, c))
    tot = q.qsize()
    stat = dict(done=0, pts=0, t0=time.time())
    stop = threading.Event()

    def hb():
        while not stop.wait(30):
            with LOCK:
                el = time.time() - stat["t0"]
                infl = len(INFLIGHT)
                rate = stat["done"] / max(1e-9, el / 60)
                eta = (tot - stat["done"]) / max(1e-9, rate)
                log("  ♥ 完成 %d/%d（%.1f 块/min，在飞 %d）已用 %.0f min，预计剩余 %.0f min" % (
                    stat["done"], tot, rate, infl, el / 60, eta))

    threading.Thread(target=hb, daemon=True).start()

    def worker():
        while True:
            try:
                j, c = q.get_nowait()
            except queue.Empty:
                return
            try:
                r = do_chunk(api, WID[j[0]], c, c + CHUNK_H * 3600000,
                             os.path.join(j[2], "parts", "%d.json" % c),
                             "%s@%s" % (j[0], ms2s(c)))
            except Exception as e:
                log("! 块异常 %s %s: %s" % (j[0], ms2s(c), str(e)[:70]))
                r = -1
            with LOCK:
                stat["done"] += 1
                if r > 0:
                    stat["pts"] += r

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        list(ex.map(lambda _: worker(), range(a.workers)))
    stop.set()
    log("取数完成：块 %d  %.0f min" % (stat["done"], (time.time() - stat["t0"]) / 60))
    if not a.assemble:
        return
    metas = []
    for j in todo:
        try:
            m = assemble(j, j[2])
            json.dump(m, open(os.path.join(j[2], "meta.json"), "w", encoding="utf-8"), ensure_ascii=False)
            metas.append(m)
            log("组装 %-16s %s 通道%2d %5.1f MB" % (m["well"], m["leak_t"], m["n_chan"], m["size_mb"]))
        except Exception as e:
            log("组装失败 %s %s：%s" % (j[0], j[1], e))
    json.dump(metas, open(os.path.join(HERE, "fetch_meta.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    log("全部完成 → wells/")


if __name__ == "__main__":
    main()
