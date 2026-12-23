# -*- coding: utf-8 -*-
"""18_fetch_neg.py —— 并行分块拉取 20 口纯无漏正常钻进负样本井（24 h × 5 s 网格）

用法：
  python 18_fetch_neg.py                  # 主控：进程级 10 并发 + 90s 硬超时拉块，并组装 data.json
  python 18_fetch_neg.py --worker wid c0 out   # 子进程单块拉取（复用主控传入的 EISC_TOK）
"""
import os
import sys
import json
import time
import subprocess
from datetime import datetime
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
NEG_DIR = os.path.join(HERE, "neg_wells")
MANIFEST = os.path.join(HERE, "neg_manifest.json")

CHUNK_H = 2
BUCKET_S = 5
BATCHES = [
    ["PIT%d" % i for i in range(1, 15)],
    ["PITTOT", "DEPTH", "BITDEP", "FLOWIN", "FLOWOUTPC", "SPP",
     "PUMP1", "PUMP2", "PUMP3", "STROKESUM", "WOB", "ROP", "CASPR", "TGAS_OUT"],
]


def run_worker(wid, c0, out_path):
    if os.path.exists(out_path):
        print("SKIP")
        return
    base = os.environ["EISC_BASE"]
    tok = os.environ["EISC_TOK"]
    proxy = os.environ.get("EISC_PROXY", "")
    px = {"http": proxy, "https": proxy} if proxy else {"http": None, "https": None}
    c1 = c0 + CHUNK_H * 3600000
    res = {}
    for grp in BATCHES:
        for attempt in range(2):
            try:
                r = requests.get(
                    base + "/drilling/drillDataByField",
                    params={
                        "wellId": wid,
                        "startTime": c0,
                        "endTime": c1,
                        "paramNames": ",".join(grp),
                    },
                    headers={"Authorization": tok},
                    proxies=px,
                    timeout=(10, 35),
                )
                j = r.json()
                data = j.get("data") or {}
                if r.status_code != 200 and not data:
                    raise RuntimeError(f"HTTP {r.status_code}")
                for k, arr in data.items():
                    pts = []
                    for it in (arr or []):
                        try:
                            t_ms = int(it.get("time"))
                            val = float(it.get("value"))
                            if val == val:
                                pts.append((t_ms, val))
                        except Exception:
                            pass
                    if pts:
                        res.setdefault(k, []).extend(sorted(set(pts)))
                break
            except Exception as e:
                if attempt == 1:
                    print(f"ERR {grp[0]}: {str(e)[:50]}")
                time.sleep(1.0)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = f"{out_path}.tmp.{os.getpid()}"
    json.dump({k: [[int(a), float(b)] for a, b in v] for k, v in res.items()},
              open(tmp, "w", encoding="utf-8"))
    os.replace(tmp, out_path)
    print("OK %d" % sum(len(v) for v in res.values()))


def assemble_well(entry, wdir):
    t0 = int(entry["start_ms"])
    t1 = int(entry["end_ms"])
    step = BUCKET_S * 1000
    n = (t1 - t0) // step + 1
    pdir = os.path.join(wdir, "parts")
    if not os.path.isdir(pdir):
        return None
    part_files = sorted(f for f in os.listdir(pdir) if f.endswith(".json"))
    if len(part_files) < 10:
        return None

    acc = {}
    for fn in part_files:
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
            col[j] = round(sum(vs) / len(vs), 5)
        if any(v is not None for v in col):
            cols[k] = col

    out_json = os.path.join(wdir, "data.json")
    s_t0 = datetime.fromtimestamp(t0 / 1000).strftime("%Y-%m-%d %H:%M")
    s_t1 = datetime.fromtimestamp(t1 / 1000).strftime("%Y-%m-%d %H:%M")
    payload = dict(
        well=entry["well"],
        wellId=entry["wellId"],
        start=s_t0,
        end=s_t1,
        leak_t=None,
        is_negative=True,
        date=entry["date"],
        footage=entry["footage"],
        grid=[t0, step, n],
        data=cols,
    )
    json.dump(payload, open(out_json, "w", encoding="utf-8"), ensure_ascii=False)
    return dict(
        well=entry["well"],
        date=entry["date"],
        n_chunks=len(part_files),
        n_grid=n,
        n_chan=len(cols),
        size_mb=round(os.path.getsize(out_json) / 1e6, 2),
        path=out_json,
    )


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        run_worker(sys.argv[2], int(sys.argv[3]), sys.argv[4])
        return

    sys.path.insert(0, RT)
    import rt_hist_fetch as F

    manifest = json.load(open(MANIFEST, encoding="utf-8"))
    tasks = []
    for entry in manifest:
        w = entry["well"]
        wid = entry["wellId"]
        d_tag = entry["date"].replace("-", "")
        wdir = os.path.join(NEG_DIR, w, d_tag)
        pdir = os.path.join(wdir, "parts")
        os.makedirs(pdir, exist_ok=True)
        t0 = int(entry["start_ms"])
        t1 = int(entry["end_ms"])
        c = t0
        while c < t1:
            p = os.path.join(pdir, f"{c}.json")
            if not os.path.exists(p):
                tasks.append((w, wid, c, p))
            c += CHUNK_H * 3600000

    print(f"负样本井 {len(manifest)} 口 | 待拉块 {len(tasks)} 块", flush=True)
    t_start = time.time()
    workers = 10
    timeout = 90

    for rnd in range(1, 4):
        todo = [x for x in tasks if not os.path.exists(x[3])]
        if not todo:
            break
        api = F.Api()
        env = dict(
            os.environ,
            PYTHONIOENCODING="utf-8",
            EISC_BASE=api.base,
            EISC_TOK=api.tok,
            EISC_PROXY=api.proxy or "",
        )
        print(f"=== 第 {rnd} 轮：{len(todo)} 块 (并发 {workers}, 超时 {timeout}s) ===", flush=True)
        pend = list(todo)
        running = {}
        done = 0
        while pend or running:
            while pend and len(running) < workers:
                w, wid, c, p = pend.pop(0)
                pr = subprocess.Popen(
                    [sys.executable, __file__, "--worker", wid, str(c), p],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    cwd=HERE,
                )
                running[pr] = (w, c, p, time.time())
            time.sleep(0.5)
            for pr in list(running):
                w, c, p, ts = running[pr]
                if pr.poll() is None:
                    if time.time() - ts > timeout:
                        pr.kill()
                        print(f"  ⌛超时 {w} {c}", flush=True)
                        running.pop(pr)
                    continue
                pr.stdout.read()
                running.pop(pr)
                done += 1
                if done % 30 == 0:
                    el = time.time() - t_start
                    print(f"  进度 {done}/{len(todo)} ({done / max(1e-3, el / 60):.1f} 块/min)", flush=True)

    # 组装 5 s 网格 data.json
    print("\n=== 组装 5 s 网格 data.json ===", flush=True)
    metas = []
    for entry in manifest:
        w = entry["well"]
        d_tag = entry["date"].replace("-", "")
        wdir = os.path.join(NEG_DIR, w, d_tag)
        m = assemble_well(entry, wdir)
        if m:
            metas.append(m)
            print(f"  ✓ {m['well']:16s} {m['date']} | {m['n_chunks']:2d}/12 块 | {m['n_chan']:2d} 通道 | {m['size_mb']:5.2f} MB", flush=True)
        else:
            print(f"  ✗ {w:16s} 块数不足(<10)", flush=True)

    meta_out = os.path.join(HERE, "neg_fetch_meta.json")
    json.dump(metas, open(meta_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n完成：已组装 {len(metas)}/{len(manifest)} 口负样本井，总用时 {time.time() - t_start:.1f}s -> {meta_out}")


if __name__ == "__main__":
    main()
