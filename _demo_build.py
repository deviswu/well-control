# -*- coding: utf-8 -*-
"""演示数据构建：宜203H1-2 2026-01-28 窗口
输出 _demo_data.json：
  pool_tab   井级池体检表（15 个通道）
  F/L        v4 原语 + v7 最终等级（逐 5 min）
  detail     两个时刻的完整中间量（08:00 达强度被拦、09:20 放行）
  series     5 min 重构池体积序列（画图）
"""
import os, sys, json, statistics, importlib.util
import numpy as np
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


m = load("m", "09_v6.py")
ev = load("ev", "08_eval7.py")
r10 = load("r10", "10_final7.py")
V7 = r10.V7_FINAL
V4, V2, C, PIT_KEYS, KEYS = m.V4, m.V2, m.C, m.PIT_KEYS, m.KEYS

WELL, FOLDER = "宜203H1-2", "20260128_0800"
T_TARGET, T_L3 = "2026-01-28 08:00", "2026-01-28 09:20"
path = os.path.join(HERE, "wells", WELL, FOLDER, "data.json")
meta = json.load(open(path, encoding="utf-8"))
lt = m.ts(meta["leak_t"])


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def hms(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S")


sw = C.StreamWell(path)
ok, why = C.well_sane(sw)
viable, pexcl, pstats = V4.well_pools(sw, V4.V4CFG)
clean = []
w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m.KEYS)
for k in viable:
    vs = [dd[k] for _, dd in w0 if k in dd]
    if vs and max(vs) > 0.01 and min(vs) >= -0.5:
        clean.append(k)
vtotal = pstats.get("vtotal") or 0.0
sig_floor = max(V4.V4CFG["sigma_floor"],
                min(V4.V4CFG["sigma_floor_cap"], V4.V4CFG["sigma_floor_rel"] * vtotal / 15.0))

ex_map = {k: r for k, r in pexcl}
pool_tab = []
for k in PIT_KEYS:
    inf = (pstats.get("info") or {}).get(k)
    if not inf:
        continue
    pool_tab.append(dict(k=k, cov=inf["cov"], mn=inf["min"], mx=inf["max"], span=inf["span"],
                         med=inf["median"], noise=inf["noise"], n=inf["n"],
                         ok=k in clean, why=ex_map.get(k, "")))

# ── v4 原语 + v7 等级 ──
ARR, BI = m.build_arrays(sw)
pu = np.zeros(sw.n)
for pk in ("PUMP1", "PUMP2", "PUMP3"):
    if pk in ARR:
        pu = np.fmax(pu, np.nan_to_num(ARR[pk], nan=0.0))
fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
fpv = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
pm = (pu > 0.05) | (fi > 1e-3)
flow_usable = bool(pm.sum() > 60 and (pm & (fpv > 0.02)).sum() / max(1, pm.sum()) > 0.5)
fp_typ = float(np.median(fpv[pm])) if pm.sum() else 0.0

F = m.features(sw, clean, (ok, why), ARR, BI, fp_typ)

# 30 min 漏速 + 5 min 重构序列
rate30, m5 = {}, {}
sw.ensure_meta(gap_min_s=V4.V4CFG["dataq_gap_min"] * 60.0,
               jump_m3=V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
               keys=list(PIT_KEYS) + ["PITTOT"])
win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, m.KEYS)
rec_ser, _ = V4.recon_v4(sw, win_all, 0, clean, pexcl, V4.V4CFG)
rec_ser, _ = V2.disp_correct_series(rec_ser, win_all, V4.V4CFG,
                                    V2.DISP_ARCHIVE.get(sw.meta.get("wellId"), {}).get("k"))
bins = {}
for t_, v_ in rec_ser:
    bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
for j in m5:
    if j - 6 in m5:
        rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5
m5ser = sorted([(sw.t0 + j * 300000, round(v, 2)) for j, v in m5.items()])

for f in F:
    f["rate30"] = round(rate30.get(f["t"], 0.0) or 0.0, 2)
    f["cum"] = f.get("cum15") if f.get("cum15") is not None else 0.0
    f["ev_ext"] = bool(f.get("has_ev_ext"))
    f["ev_int"] = bool(f.get("has_ev_int"))
    f["gain"] = bool(f.get("gain"))
    f["n_inter"] = len(f.get("inter") or [])
    f["lost"] = bool(f.get("lost_return"))
ev.add_derived([dict(pts=F)])
L = ev.levels_v7(F, flow_usable=flow_usable, **V7)

timeline = []
for f, o in zip(F, L):
    timeline.append(dict(t=o["t"], lab=hm(o["t"]), k5=f["k5"], sigma=f["sigma"], ks=f["ks"],
                         cum=f["cum"], raw=f["lv_raw"], lv=o["lv"], dir=o["dir"] or "",
                         rt=f["rt_ops"], ps=f["pstate"], npool=f["npool"], rate30=f["rate30"],
                         ev=bool(f["ev_ext"]), tr=bool(f["transfer"]), lost=bool(f["lost"]),
                         persist=f["persist"], hot_ok=bool(o.get("hot_ok")), why=o["why"],
                         nint=len(f["inter"] or [])))

# ── v4 内部状态（σ̂ 静默样本、hot 计时）──
V2.corroboration = m.corr_capture
cfg = dict(m.FEATCFG)
cfg["step_sec"] = 300
cfg["sigma_prior"] = 0.0384
st = dict(stop_ms=None, stop_dir=None, clean=[], k5_hist=[])
st["well_sane"], st["well_sane_why"] = ok, why
t_target, t_l3 = m.ts(T_TARGET), m.ts(T_L3)
ms = sw.t0 + max(cfg["calib_min"], 60) * 60000 // 2
snap = {}
while ms <= sw.t1:
    r = V4.judge_v4(sw, ms, KEYS, st, cfg)
    if ms in (t_target, t_l3):
        snap[ms] = dict(quiet=list(st.get("k5_quiet", [])), hot=dict(st.get("hot") or {}),
                        persist=st.get("persist"), gates=list(r.get("gates") or []),
                        rt_detail=r.get("rt_detail") or {}, th=r.get("th") or {},
                        sigma_src=r.get("sigma_src"), evidence=r.get("evidence") or {},
                        interference=list(r.get("interference") or []),
                        l3_blocks=list(r.get("l3_blocks") or []), note=r.get("note") or "")
    ms += 300 * 1000
V2.corroboration = m._ORIG


def detail_at(ms_end, sd):
    win = sw.win(ms_end, cfg["window_min"], KEYS)
    gwin = sw.win(ms_end, cfg["gauge_min"], KEYS)
    rec, _ = V4.recon_v4(sw, win, sw.i_at(ms_end - cfg["window_min"] * 60000), clean, pexcl, cfg)
    rec, did = V2.disp_correct_series(rec, win, cfg,
                                      V2.DISP_ARCHIVE.get(sw.meta.get("wellId"), {}).get("k"))
    rec = V2.median_filter(rec, cfg["median_filter"])
    xs = [t / 60000.0 for t, _ in rec]
    ys = [v for _, v in rec]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    Sxx = sum((x - mx) ** 2 for x in xs)
    Sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(len(xs)))
    k5 = Sxy / Sxx if Sxx else 0.0
    ns = max(1, min(10, len(rec) // 2))
    net5 = statistics.fmean(ys[-ns:]) - statistics.fmean(ys[:ns])
    grec, _ = V4.recon_v4(sw, gwin, sw.i_at(ms_end - cfg["gauge_min"] * 60000), clean, pexcl, cfg)
    grec, _ = V2.disp_correct_series(grec, gwin, cfg,
                                     V2.DISP_ARCHIVE.get(sw.meta.get("wellId"), {}).get("k"))
    grec = V2.median_filter(grec, cfg["median_filter"])
    ng = max(1, min(10, len(grec) // 2))
    fmean = statistics.fmean([v for _, v in grec[:ng]])
    lmean = statistics.fmean([v for _, v in grec[-ng:]])
    quiet = [v for _, v in sd["quiet"]]
    med = statistics.median(quiet)
    mad = 1.4826 * statistics.median([abs(v - med) for v in quiet])
    av = sorted(abs(v) for v in quiet)
    q25 = av[max(0, int(len(av) * 0.25) - 1)] / 0.3186
    base_excl, base_parts = 0.0, []
    for k, _ in pexcl:
        vs = [d[k] for _, d in win if k in d]
        if vs:
            base_excl += statistics.median(vs)
            base_parts.append((k, round(statistics.median(vs), 3)))
    offs = [d["PITTOT"] - sum(d.get(k, 0.0) for k in PIT_KEYS if k in d)
            for _, d in win if "PITTOT" in d and sum(d.get(k, 0.0) for k in PIT_KEYS if k in d) > 0]
    base_off = statistics.median(offs) if offs else 0.0
    pool_ends = []
    for k in clean:
        vs = [d[k] for _, d in win if k in d]
        if len(vs) > 3:
            pool_ends.append(dict(k=k, a=statistics.median(vs[:max(1, len(vs) // 5)]),
                                  b=statistics.median(vs[-max(1, len(vs) // 5):])))
    ser = [(t, v) for i, (t, v) in enumerate(rec) if i % 6 == 0 or i == len(rec) - 1]
    return dict(t=ms_end, label=hm(ms_end), win_n=len(win),
                win_first=hms(win[0][0]), win_last=hms(win[-1][0]),
                clean=clean, base_excl=base_excl, base_parts=base_parts, base_off=base_off,
                base_total=base_excl + base_off, disp=did, pool_ends=pool_ends,
                ser=[(hms(t), round(v, 3)) for t, v in ser],
                slope=dict(n=len(rec), mx=mx, my=my, Sxx=Sxx, Sxy=Sxy, k5=k5, net5=net5, ns=ns),
                cum=dict(first_mean=fmean, last_mean=lmean, cum15=lmean - fmean, ng=ng,
                         n=len(grec), t_first=hms(gwin[0][0]), t_last=hms(gwin[-1][0])),
                sigma=dict(n=len(quiet), median=med, mad=mad, q25=q25, raw=min(mad, q25),
                           floor=sig_floor, vals=[round(v, 4) for v in quiet],
                           first=hm(sd["quiet"][0][0]), last=hm(sd["quiet"][-1][0])),
                hot=dict(d={str(k): hm(v) for k, v in sd["hot"].items()}, persist=sd["persist"]),
                gates=sd["gates"], rt=sd["rt_detail"], th=sd["th"], sigma_src=sd["sigma_src"],
                evidence=sd["evidence"], interference=sd["interference"],
                l3_blocks=sd["l3_blocks"], note=sd["note"])


detail = {str(k): detail_at(k, v) for k, v in snap.items()}

out = dict(well=WELL, folder=FOLDER, leak_t=meta["leak_t"], lt=lt, well_sane=[ok, why],
           vtotal=vtotal, sig_floor=sig_floor, flow_usable=flow_usable, fp_typ=round(fp_typ, 4),
           pool_tab=pool_tab, clean=clean, excluded=pexcl, timeline=timeline,
           detail=detail, m5=m5ser, target=str(t_target), l3=str(t_l3),
           cfg={k: (list(v) if isinstance(v, tuple) else v)
                for k, v in V4.V4CFG.items() if isinstance(v, (int, float, str, tuple))},
           v7={k: (list(v) if isinstance(v, tuple) else v) for k, v in V7.items()})
json.dump(out, open(os.path.join(HERE, "_demo_data.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

# 自校验
tl = {r["t"]: r for r in timeline}
dd = detail[str(t_target)]
print("Sxx=%.3f Sxy=%.4f k5=%.6f vs v4 %.6f | cum15=%.4f vs v4 %.4f | sigma=%.4f vs v4 %.4f"
      % (dd["slope"]["Sxx"], dd["slope"]["Sxy"], dd["slope"]["k5"], tl[t_target]["k5"] or 0,
         dd["cum"]["cum15"], tl[t_target]["cum"] or 0, dd["sigma"]["raw"], tl[t_target]["sigma"] or 0))
print("v7 timeline 07:00-09:30:")
for r in timeline:
    if m.ts("2026-01-28 07:00") <= r["t"] <= m.ts("2026-01-28 09:30"):
        print("  %s raw=%d lv=%d k5=%+.3f sg=%.3f cum=%+.2f r30=%5.1f ev=%-5s hot=%-5s why=%s"
              % (r["lab"], r["raw"], r["lv"], r["k5"] or 0, r["sigma"] or 0, r["cum"] or 0,
                 r["rate30"] or 0, r["ev"], r["hot_ok"], r["why"]))
print("m5 points", len(m5ser), "timeline", len(timeline))
