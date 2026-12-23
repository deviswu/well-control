# -*- coding: utf-8 -*-
"""扫几个候选窗口，只打印事件前后 2 h，用于挑选演示用窗口。"""
import os, sys, json, importlib.util, statistics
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


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def run(KEY):
    well, folder = KEY.split("/")
    path = os.path.join(HERE, "wells", well, folder, "data.json")
    if not os.path.exists(path):
        print("missing", path)
        return
    meta = json.load(open(path, encoding="utf-8"))
    lt = m.ts(meta["leak_t"])
    sw = m.C.StreamWell(path)
    ok, why = m.C.well_sane(sw)
    viable, pexcl, pstats = m.V4.well_pools(sw, m.V4.V4CFG)
    clean = []
    w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m.KEYS)
    for k in viable:
        vs = [dd[k] for _, dd in w0 if k in dd]
        if vs and max(vs) > 0.01 and min(vs) >= -0.5:
            clean.append(k)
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
    # rate30
    rate30 = {}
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
    print("\n==== %s  leak=%s  pool=%d vtot=%s flow=%s" % (KEY, meta["leak_t"], len(clean),
                                                          pstats.get("vtotal"), flow_usable))
    for f, o in zip(F, L):
        if not (lt - 90 * 60000 <= o["t"] <= lt + 120 * 60000):
            continue
        print("%s raw=%d lv=%d %s ks=%6.1f k5=%+6.3f sg=%.3f cum=%+6.2f np=%d %s ps=%s ev=%s tr=%s lost=%s why=%s"
              % (hm(o["t"]), f["lv_raw"], o["lv"], o["dir"] or "-", f["ks"] or 0, f["k5"] or 0,
                 f["sigma"] or 0, f["cum"] or 0, f["npool"], f["rt_ops"], f["pstate"],
                 f["ev_ext"], f["transfer"], f["lost"], o["why"]))


for k in sys.argv[1:]:
    run(k)
