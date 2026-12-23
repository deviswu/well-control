# -*- coding: utf-8 -*-
"""列出某窗口的逐点判读时间线（v4 原语 + v7 最终等级），用于挑选演示点。"""
import os, sys, json, importlib.util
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

KEY = sys.argv[1] if len(sys.argv) > 1 else "苏10-60-58/20251106_1030"
well, folder = KEY.split("/")
path = os.path.join(HERE, "wells", well, folder, "data.json")
meta = json.load(open(path, encoding="utf-8"))
lt = m.ts(meta["leak_t"])
print("leak_t:", meta["leak_t"])

sw = m.C.StreamWell(path)
ok, why = m.C.well_sane(sw)
viable, pexcl, pstats = m.V4.well_pools(sw, m.V4.V4CFG)
clean = []
w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m.KEYS)
for k in viable:
    vs = [dd[k] for _, dd in w0 if k in dd]
    if vs and max(vs) > 0.01 and min(vs) >= -0.5:
        clean.append(k)
print("well_sane", ok, why, "| vtotal", pstats.get("vtotal"), "| viable", viable)
print("clean", clean)
for k, r in pexcl:
    print("  excl", k, r)

ARR, BI = m.build_arrays(sw) if clean else (None, None)
pu = np.zeros(sw.n)
for pk in ("PUMP1", "PUMP2", "PUMP3"):
    if pk in ARR:
        pu = np.fmax(pu, np.nan_to_num(ARR[pk], nan=0.0))
fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
fpv = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
pm = (pu > 0.05) | (fi > 1e-3)
flow_usable = bool(pm.sum() > 60 and (pm & (fpv > 0.02)).sum() / max(1, pm.sum()) > 0.5)
fp_typ = float(np.median(fpv[pm])) if pm.sum() else 0.0
print("flow_usable", flow_usable, "fp_typ", round(fp_typ, 3))

F = m.features(sw, clean, (ok, why), ARR, BI, fp_typ)

# 30 min 窗漏速（m³/h）：与 07_build_feats.py 同口径
import statistics
rate30 = {}
if clean:
    sw.ensure_meta(gap_min_s=m.V4.V4CFG["dataq_gap_min"] * 60.0,
                   jump_m3=m.V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                   keys=list(m.PIT_KEYS) + ["PITTOT"])
    win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, m.KEYS)
    rec_ser, _ = m.V4.recon_v4(sw, win_all, 0, clean, pexcl, m.V4.V4CFG)
    bins = {}
    for t_, v_ in rec_ser:
        bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
    m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
    for j in m5:
        if j - 6 in m5:
            rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5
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


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


out = []
for f, o in zip(F, L):
    d = dict(t=hm(o["t"]), raw=f["lv_raw"], lv=o["lv"], dir=o["dir"], ks=f["ks"], k5=f["k5"],
             sg=f["sigma"], cum=f["cum15"] or 0.0, npool=f["npool"], rt=f["rt_ops"],
             ps=f["pstate"], ev=bool(f["ev_ext"]), evi=bool(f["ev_int"]), tr=bool(f["transfer"]),
             lost=bool(f["lost_return"]), cold=bool(f["cold"]), dq=bool(f["dataq"]),
             persist=f["persist"], nint=len(f["inter"] or []), r30=f["rate30"], why=o["why"])
    out.append(d)
json.dump(dict(key=KEY, leak_t=meta["leak_t"], lt=lt, clean=clean, vtotal=pstats.get("vtotal"),
               pool_info=pstats.get("info"), excl=pexcl, flow_usable=flow_usable,
               fp_typ=round(fp_typ, 4), tl=out),
          open(os.path.join(HERE, "_tl_%s.json" % folder), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

for d in out:
    if d["raw"] or d["lv"]:
        print("%s raw=%d lv=%d %s ks=%s k5=%s sg=%s cum=%+.2f np=%d %s ps=%s ev=%s tr=%s lost=%s why=%s"
              % (d["t"], d["raw"], d["lv"], d["dir"], d["ks"], d["k5"], d["sg"],
                 d["cum"], d["npool"], d["rt"], d["ps"], d["ev"], d["tr"], d["lost"], d["why"]))
