# -*- coding: utf-8 -*-
"""23_parse_material_and_fetch_new.py —— 解析《材料》巡检日报 Excel + 拉取 7 个近期新增盲测窗 + 钻井液/地层历史

任务：
  1) 解析 材料/长城钻探总部EISC事故复杂巡检日报 (2026-12-10).xlsx -> material_leaks.json
  2) 并行拉取 7 个 2026-10-26 ~ 2026-12-04 新增井漏的 12 h × 5 s 实时流 -> new_wells/ + new_test_manifest.json
     （含 TORQUE 等 29 通道；边31-327 2026-10-21 07:30 由 case_bian31327/data.json 直接切片）
  3) 拉取全部 ~93 口井的 /fluidPerf/list（密度/漏斗粘度/地层）与 /drillinglogs/list 的 curDayHorizon，
     并为 6 口新增井补齐 well_context.json -> well_geo_fluid.json

用法：
  python 23_parse_material_and_fetch_new.py
  python 23_parse_material_and_fetch_new.py --worker wid c0 out
"""
import os
import sys
import re
import json
import time
import math
import subprocess
import collections
import importlib.util
from datetime import datetime, timedelta
import openpyxl
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"

EXCEL_PATH = os.path.join(HERE, "材料", "长城钻探总部EISC事故复杂巡检日报 (2026-12-10).xlsx")
MAT_OUT = os.path.join(HERE, "material_leaks.json")
NEW_DIR = os.path.join(HERE, "new_wells")
NEW_MANIFEST = os.path.join(HERE, "new_test_manifest.json")
CTX_PATH = os.path.join(HERE, "well_context.json")
GEO_OUT = os.path.join(HERE, "well_geo_fluid.json")

CHUNK_H = 2
BUCKET_S = 5
BATCHES = [
    ["PIT%d" % i for i in range(1, 11)],
    ["PIT11", "PIT12", "PIT13", "PIT14", "PITTOT", "DEPTH", "BITDEP", "FLOWIN", "FLOWOUTPC", "SPP"],
    ["PUMP1", "PUMP2", "PUMP3", "STROKESUM", "WOB", "ROP", "TORQUE", "CASPR", "TGAS_OUT"],
]

NEW_BLIND_TARGETS = [
    ("边台-H103", "LH00034294", "2026-10-26 15:51"),
    ("宜庆21-17X1", "LH00005491", "2026-11-01 23:00"),
    ("米75-02-MC9", "CQ00144848", "2026-11-05 23:00"),
    ("宜10-14-58X2", "LH00034407", "2026-11-06 15:00"),
    ("宜10-14-58X2", "LH00034407", "2026-11-09 18:30"),
    ("苏10-45-33H", "CQ00147259", "2026-11-23 03:00"),
    ("足220", "XN00002447", "2026-12-04 03:30"),
]

CANON_FORMATIONS = [
    ("刘家沟", ("刘家沟",)),
    ("石千峰", ("石千峰",)),
    ("石盒子", ("石盒子", "盒")),
    ("太古界/潜山", ("太古界", "潜山", "花岗岩")),
    ("沙河街", ("沙河街", "沙一", "沙二", "沙三", "沙四", "兴隆台")),
    ("茅口", ("茅口",)),
    ("栖霞", ("栖霞",)),
    ("东营", ("东营",)),
    ("沙溪庙", ("沙溪庙",)),
    ("龙马溪", ("龙马溪", "五峰")),
    ("馆陶", ("馆陶",)),
    ("山西", ("山西",)),
    ("平原", ("平原",)),
    ("古近系", ("古近系", "渐新", "始新")),
    ("须家河", ("须家河", "须六", "须四", "须二")),
    ("自流井", ("自流井",)),
    ("飞仙关", ("飞仙关",)),
    ("嘉陵江", ("嘉陵江",)),
    ("韩家店", ("韩家店",)),
]


def normalize_formation(raw_str):
    if not raw_str:
        return "其他"
    s = str(raw_str).strip()
    for canon, kws in CANON_FORMATIONS:
        for kw in kws:
            if kw in s:
                return canon
    return "其他"


def _to_float(v):
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _norm_dt(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    s = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s[:19], fmt).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass
    m = re.match(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})\s*(\d{1,2}):(\d{2})", s)
    if m:
        return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d} {int(m[4]):02d}:{int(m[5]):02d}"
    return None


def parse_material_excel():
    wb = openpyxl.load_workbook(EXCEL_PATH, data_only=True)
    dedup = {}
    for sname in wb.sheetnames:
        ws = wb[sname]
        hdr_row = None
        col_map = {}
        for r in range(1, min(5, ws.max_row + 1)):
            vals = [str(ws.cell(r, c).value or "").replace("\n", "").strip()
                    for c in range(1, min(30, ws.max_column + 1))]
            if "井号" in vals:
                hdr_row = r
                for c, v in enumerate(vals, 1):
                    if v:
                        col_map[v] = c
                break
        if not hdr_row:
            continue
        for r in range(hdr_row + 1, ws.max_row + 1):
            w = ws.cell(r, col_map.get("井号", 3)).value
            if not w or not str(w).strip():
                continue
            w = str(w).strip()
            tp = str(ws.cell(r, col_map.get("报警类型", 8)).value or "").strip()
            if "漏" not in tp:
                continue
            t_raw = ws.cell(r, col_map.get("发生时间", 5)).value
            t_occ = _norm_dt(t_raw) or str(t_raw or "").strip()[:16]
            dep = _to_float(ws.cell(r, col_map.get("当前井深（米）", 9)).value)
            ops_occ = str(ws.cell(r, col_map.get("发生时工况", 6)).value or "").strip()
            cause = str(ws.cell(r, col_map.get("分析原因", 16)).value or "").strip()

            m_fm = re.search(r"(?:地层|层位)[：:\s]*([^\n，,；;。 ]{2,20})", cause)
            fm_raw = m_fm.group(1) if m_fm else cause
            fm_norm = normalize_formation(fm_raw)

            cause_tags = [kw for kw in ("裂缝", "亏空", "易漏", "溶洞", "孔隙", "断层", "风化壳", "潜山", "砂岩", "灰岩") if kw in cause]
            onset_ops = [op for op in ("钻进", "起钻", "下钻", "循环", "划眼", "通井", "固井", "下套管", "接单根", "提排量", "承压") if op in ops_occ]

            is_future = bool(re.match(r"^2026-1[0-2]-", t_occ) and t_occ[:10] >= "2026-10-21")
            rec = dict(
                sheet=sname, well=w, t_occ=t_occ, dep=dep,
                formation_raw=fm_raw[:30], formation_norm=fm_norm,
                cause_tags=cause_tags, onset_ops=onset_ops,
                is_future=is_future,
            )
            key = (w, t_occ[:13])
            if key not in dedup or sname == "事故解除井":
                dedup[key] = rec

    out = sorted(dedup.values(), key=lambda x: (x["t_occ"], x["well"]))
    json.dump(out, open(MAT_OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    fm_cnt = collections.Counter(x["formation_norm"] for x in out)
    print(f"解析巡检日报 Excel -> {len(out)} 条唯一井漏记录 ({len(set(x['well'] for x in out))} 口井)")
    print("地层分布 Top 10:", fm_cnt.most_common(10))
    return out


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
                    params={"wellId": wid, "startTime": c0, "endTime": c1, "paramNames": ",".join(grp)},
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


def fetch_new_windows(api):
    tasks = []
    jobs = []
    for w, wid, leak_t in NEW_BLIND_TARGETS:
        lt_dt = datetime.strptime(leak_t, "%Y-%m-%d %H:%M")
        t0_dt = lt_dt - timedelta(hours=8)
        t1_dt = lt_dt + timedelta(hours=4)
        t0_ms = int(t0_dt.timestamp() * 1000)
        t1_ms = int(t1_dt.timestamp() * 1000)
        tag = t0_dt.strftime("%Y%m%d_%H%M")
        wdir = os.path.join(NEW_DIR, w, tag)
        pdir = os.path.join(wdir, "parts")
        os.makedirs(pdir, exist_ok=True)
        jobs.append((w, wid, leak_t, t0_ms, t1_ms, wdir, tag))
        c = t0_ms
        while c < t1_ms:
            p = os.path.join(pdir, f"{c}.json")
            if not os.path.exists(p):
                tasks.append((w, wid, c, p))
            c += CHUNK_H * 3600000

    print(f"\n新增盲测窗 {len(jobs)} 个 | 待拉块 {len(tasks)} 块", flush=True)
    if tasks:
        import rt_hist_fetch as F
        for rnd in range(1, 4):
            todo = [x for x in tasks if not os.path.exists(x[3])]
            if not todo:
                break
            if rnd > 1:
                api = F.Api()
            env = dict(os.environ, PYTHONIOENCODING="utf-8",
                       EISC_BASE=api.base, EISC_TOK=api.tok, EISC_PROXY=api.proxy or "")
            print(f"  第 {rnd} 轮: 待拉 {len(todo)} 块 (并发 6, 超时 120s)", flush=True)
            pend = list(todo)
            running = {}
            done = 0
            while pend or running:
                while pend and len(running) < 6:
                    w, wid, c, p = pend.pop(0)
                    pr = subprocess.Popen(
                        [sys.executable, __file__, "--worker", wid, str(c), p],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=HERE,
                    )
                    running[pr] = (w, c, time.time())
                time.sleep(0.5)
                for pr in list(running):
                    w, c, ts = running[pr]
                    if pr.poll() is None:
                        if time.time() - ts > 120:
                            pr.kill()
                            print(f"    ⌛超时 {w} {c}", flush=True)
                            running.pop(pr)
                        continue
                    msg = (pr.stdout.read() or b"").decode("utf-8", "replace").strip().replace("\n", " | ")
                    running.pop(pr)
                    done += 1
                    print(f"    [{done}/{len(todo)}] {w} {c}: {msg[:40]}", flush=True)

    # 组装 5 s 网格
    manifest = []
    step = BUCKET_S * 1000
    for w, wid, leak_t, t0_ms, t1_ms, wdir, tag in jobs:
        pdir = os.path.join(wdir, "parts")
        parts = sorted(f for f in os.listdir(pdir) if f.endswith(".json"))
        if len(parts) < 4:
            print(f"  ✗ {w} {leak_t}: 块不足 ({len(parts)}/6)")
            continue
        n = (t1_ms - t0_ms) // step + 1
        acc = {}
        for fn in parts:
            dd = json.load(open(os.path.join(pdir, fn), encoding="utf-8"))
            for k, pts in dd.items():
                acc.setdefault(k, []).extend((int(a), float(b)) for a, b in pts)
        cols = {}
        for k, pts in acc.items():
            pts.sort()
            col = [None] * n
            buf = {}
            for tt, v in pts:
                j = (tt - t0_ms) // step
                if 0 <= j < n:
                    buf.setdefault(j, []).append(v)
            for j, vs in buf.items():
                col[j] = round(sum(vs) / len(vs), 5)
            if any(v is not None for v in col):
                cols[k] = col
        out_json = os.path.join(wdir, "data.json")
        s_t0 = datetime.fromtimestamp(t0_ms / 1000).strftime("%Y-%m-%d %H:%M")
        s_t1 = datetime.fromtimestamp(t1_ms / 1000).strftime("%Y-%m-%d %H:%M")
        json.dump(dict(well=w, wellId=wid, start=s_t0, end=s_t1, leak_t=leak_t,
                       is_future=True, grid=[t0_ms, step, n], data=cols),
                  open(out_json, "w", encoding="utf-8"), ensure_ascii=False)
        info = dict(well=w, wellId=wid, leak_t=leak_t, folder=tag,
                    n_chunks=len(parts), n_chan=len(cols),
                    size_mb=round(os.path.getsize(out_json) / 1e6, 2), path=out_json)
        manifest.append(info)
        print(f"  ✓ {w:15s} {leak_t} | {len(parts)}/6 块 | {len(cols)} 通道 | {info['size_mb']:4.2f} MB", flush=True)

    json.dump(manifest, open(NEW_MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return manifest


def fetch_geo_fluid(api):
    spec_ctx = importlib.util.spec_from_file_location("ctx", os.path.join(HERE, "20_fetch_well_context.py"))
    ctx_mod = importlib.util.module_from_spec(spec_ctx)
    spec_ctx.loader.exec_module(ctx_mod)

    px = {"http": api.proxy, "https": api.proxy} if api.proxy else {"http": None, "https": None}
    ctx_map = json.load(open(CTX_PATH, encoding="utf-8")) if os.path.exists(CTX_PATH) else {}

    # 补齐新增 6 口井的 well_context
    new_wells = {w: wid for w, wid, _ in NEW_BLIND_TARGETS}
    updated_ctx = False
    for w, wid in new_wells.items():
        if w not in ctx_map:
            ctx_map[w] = ctx_mod.fetch_well(api, px, w, wid)
            updated_ctx = True
            print(f"  补齐新增井上下文: {w}", flush=True)
    if updated_ctx:
        json.dump(ctx_map, open(CTX_PATH, "w", encoding="utf-8"), ensure_ascii=False)

    geo = {}
    if os.path.exists(GEO_OUT):
        try:
            geo = json.load(open(GEO_OUT, encoding="utf-8"))
        except Exception:
            geo = {}

    wells = sorted(ctx_map.keys())
    todo = [w for w in wells if w not in geo]
    print(f"\n拉取 /fluidPerf/list + 层位 ({len(wells)} 口井，待拉 {len(todo)} 口)...", flush=True)
    t0 = time.time()
    for i, w in enumerate(todo, 1):
        wid = ctx_map[w].get("wellId")
        fp_rows = []
        hz_rows = []
        if wid:
            for attempt in range(2):
                try:
                    r = requests.get(api.base + "/fluidPerf/list", params={"wellId": wid},
                                     headers={"Authorization": api.tok}, proxies=px, timeout=(10, 25))
                    for row in (r.json().get("data") or []):
                        den = _to_float(row.get("fluidDensity"))
                        fv = _to_float(row.get("funnelViscosity"))
                        dp = _to_float(row.get("samplingDepth"))
                        fm = str(row.get("formation") or "").strip()
                        if den is not None or fm:
                            fp_rows.append(dict(depth=dp, density=den, fv=fv,
                                                formation=fm, formation_norm=normalize_formation(fm)))
                    break
                except Exception:
                    time.sleep(0.4)
            for attempt in range(2):
                try:
                    r = requests.get(api.base + "/drillinglogs/list", params={"wellId": wid},
                                     headers={"Authorization": api.tok}, proxies=px, timeout=(10, 25))
                    for row in (r.json().get("data") or []):
                        d = ctx_mod._norm_date(row.get("curDate") or row.get("currentsDate"))
                        hz = str(row.get("curDayHorizon") or "").strip()
                        md = _to_float(row.get("curDayMd"))
                        if d and hz:
                            hz_rows.append(dict(date=d, md=md, horizon=hz, horizon_norm=normalize_formation(hz)))
                    break
                except Exception:
                    time.sleep(0.4)
        fp_rows.sort(key=lambda x: (x["depth"] is None, x["depth"] or 0.0))
        hz_rows.sort(key=lambda x: x["date"])
        geo[w] = dict(wellId=wid, fluids=fp_rows, horizons=hz_rows)
        if i % 20 == 0 or i == len(todo):
            json.dump(geo, open(GEO_OUT, "w", encoding="utf-8"), ensure_ascii=False)
            print(f"  geo {i}/{len(todo)} ({time.time() - t0:.1f}s)", flush=True)
    json.dump(geo, open(GEO_OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"→ 已保存 {GEO_OUT} ({sum(1 for g in geo.values() if g['fluids'])}/{len(geo)} 有钻井液性能, "
          f"{sum(1 for g in geo.values() if g['horizons'])}/{len(geo)} 有日志层位)")


def lookup_geo_fluid(geo_ctx, depth_m, date_str):
    """严格因果查询当前深度/日期及之前的钻井液密度、近期提密度幅度、地层层位家族。"""
    if not geo_ctx:
        return 1.20, 0.0, "其他"
    fluids = geo_ctx.get("fluids") or []
    horizons = geo_ctx.get("horizons") or []

    # 1) 因果钻井液密度：取 <= depth_m + 30 m 的有效密度样本（若无深度则取最浅样本）
    dens = []
    fms = []
    for f in fluids:
        d = f.get("depth")
        if depth_m is not None and math.isfinite(depth_m) and d is not None and d > depth_m + 30.0:
            continue
        if f.get("density") is not None and 0.8 <= f["density"] <= 2.8:
            dens.append(f["density"])
        if f.get("formation_norm") and f["formation_norm"] != "其他":
            fms.append(f["formation_norm"])
    if not dens and fluids:
        for f in fluids[:2]:
            if f.get("density") is not None and 0.8 <= f["density"] <= 2.8:
                dens.append(f["density"])
    cur_den = dens[-1] if dens else 1.20
    den_rise = max(0.0, cur_den - min(dens[-5:])) if len(dens) >= 2 else 0.0

    # 2) 因果层位：优先取 <= date_str 的最新 curDayHorizon，否则取 fluidPerf.formation
    hz_norm = "其他"
    if date_str:
        cands = [h["horizon_norm"] for h in horizons if h["date"] <= date_str and h.get("horizon_norm") != "其他"]
        if cands:
            hz_norm = cands[-1]
    if hz_norm == "其他" and fms:
        hz_norm = fms[-1]
    return cur_den, den_rise, hz_norm


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        run_worker(sys.argv[2], int(sys.argv[3]), sys.argv[4])
        return

    parse_material_excel()

    sys.path.insert(0, RT)
    import rt_hist_fetch as F
    api = F.Api()
    fetch_new_windows(api)
    fetch_geo_fluid(api)


if __name__ == "__main__":
    main()
