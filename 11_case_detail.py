# -*- coding: utf-8 -*-
"""5 个「井漏特征明显」案例的逐判据明细 → cases.json（供报告绘图与验证表）"""
import sys, os, json, statistics, importlib.util
from datetime import datetime
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
BASE = os.path.join(RT, "full_life")
sys.path.insert(0, BASE); sys.path.insert(0, RT)
import fl_core as C
import alarm_v2 as V2
import fl_v4 as V4
from hist_replay import PIT_KEYS

spec = importlib.util.spec_from_file_location("v6mod", os.path.join(HERE, "09_v6.py"))
V6 = importlib.util.module_from_spec(spec)
_argv = list(sys.argv); sys.argv = [_argv[0]]
spec.loader.exec_module(V6)
sys.argv = _argv

KEYS = V6.KEYS
CASES = [
    "长宁H2-12/20240826_2215",
    "苏11-48-47H/20260927_2200",
    "宜10-23-57/20260711_1100",
    "宜庆13-68H81/20260131_1600",
    "资227/20260228_1130",
]


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def main():
    REC = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
    recs = {(r["well"], (r["t"] or "")[:16]): r for r in REC}
    out = {}
    for key in CASES:
        well, folder = key.split("/")
        p = os.path.join(HERE, "wells", well, folder, "data.json")
        if not os.path.exists(p):
            print("× 缺", key)
            continue
        meta = json.load(open(p, encoding="utf-8"))
        tk = "%s-%s-%s %s:%s" % (folder[0:4], folder[4:6], folder[6:8], folder[9:11], folder[11:13])
        rec = recs.get((well, tk)) or {}
        sw = C.StreamWell(p)
        ok, why = C.well_sane(sw)
        viable, pexcl, pstats = V4.well_pools(sw, V4.V4CFG)
        w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, KEYS)
        clean = [k for k in viable if (lambda vs: vs and max(vs) > 0.01 and min(vs) >= -0.5)(
            [dd[k] for _, dd in w0 if k in dd])]
        ARR, BI = V6.build_arrays(sw)
        _pu = np.zeros(sw.n)
        for _pk in ("PUMP1", "PUMP2", "PUMP3"):
            if _pk in ARR:
                _pu = np.fmax(_pu, np.nan_to_num(ARR[_pk], nan=0.0))
        _fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
        _pm = (_pu > 0.05) | (_fi > 1e-3)
        _fp = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
        fp_typ = float(np.median(_fp[_pm])) if _pm.sum() > 60 else 0.0
        F = V6.features(sw, clean, (ok, why), ARR, BI, fp_typ)
        # 连续重构 + 30 min 漏速
        sw.ensure_meta(gap_min_s=120.0, jump_m3=0.5, jump_gap_s=60.0, keys=list(PIT_KEYS) + ["PITTOT"])
        ser = V4.recon_v4(sw, w0, 0, clean, pexcl, V4.V4CFG)[0]
        bins = {}
        for t_, v_ in ser:
            bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
        m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
        for f in F:
            j = (f["t"] - sw.t0) // 300000
            f["rate30"] = round(-(m5.get(j, np.nan) - m5.get(j - 6, np.nan)) / 0.5, 2) \
                if (j in m5 and j - 6 in m5) else 0.0
            f["pit"] = round(m5.get(j, np.nan), 2) if j in m5 else None
            f["flowpc"] = f.get("flowpc")
        # 出口返出率可用性
        pu = np.zeros(sw.n)
        for pk in ("PUMP1", "PUMP2", "PUMP3"):
            if pk in ARR:
                pu = np.fmax(pu, np.nan_to_num(ARR[pk], nan=0.0))
        fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
        fpv = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
        pm = (pu > 0.05) | (fi > 1e-3)
        flow_usable = bool(pm.sum() > 60 and ((pm & (fpv > 0.02)).sum() / max(1, pm.sum())) > 0.5)
        print("   fp_typ=%.3f flow_usable=%s" % (fp_typ, flow_usable))
        # 各方案等级
        Ls = {}
        for name, kw in V6.VARIANTS.items():
            Ls[name] = {o["t"]: o for o in V6.levels(F, flow_usable=flow_usable, **kw)}
        pts = []
        for f in F:
            d = dict(
                t=f["t"], hm=hm(f["t"]), pit=f["pit"], cum=f["cum15"],
                rate=(abs(f["cum15"] or 0) * 6.0) if f["cum15"] is not None else None,
                rate30=f.get("rate30"), ks=f["ks"] if "ks" in f else None,
                k5=f.get("k5"), sigma=f.get("sigma"),
                ops=f["rt_ops"], ps=f["pstate"],
                spprel=f.get("spp_rel"), flowrel=f.get("flow_rel"), flowpc=f.get("flowpc"),
                lost=f["lost_return"], transfer=f["transfer"],
                ext=f["ext"], intr=f["intr"],
                lvraw=f.get("lv_raw"), inter=f.get("inter"),
                v4=Ls["v4"][f["t"]]["lv"], v5=Ls["v5"][f["t"]]["lv"], v6=Ls["v6"][f["t"]]["lv"],
                v4why=Ls["v4"][f["t"]]["why"], v6why=Ls["v6"][f["t"]]["why"],
            )
            # 斜率用 k5/σ 展示
            d["kslope"] = round((f.get("k5") or 0) / (f.get("sigma") or 0.0384), 2)
            pts.append(d)
        out[key] = dict(well=well, folder=folder, leak_t=meta["leak_t"],
                        record=dict(depth=rec.get("depth"), rate=rec.get("rate_m3h"),
                                    vol=rec.get("vol_m3"), form=rec.get("form"),
                                    cause=(rec.get("cause") or ""),
                                    ops_raw=(rec.get("ops_raw") or ""),
                                    measures=(rec.get("measures") or "")),
                        pools=len(viable), clean=clean, vtotal=pstats.get("vtotal"),
                        flow_usable=flow_usable, grid=meta["grid"],
                        points=pts)
        print("%-16s %s 池%2d 点%3d | 三级点 v4 %d v5 %d v6 %d" % (
            well, meta["leak_t"], len(viable), len(pts),
            sum(1 for x in pts if x["v4"] >= 3), sum(1 for x in pts if x["v5"] >= 3),
            sum(1 for x in pts if x["v6"] >= 3)))
    json.dump(out, open(os.path.join(HERE, "cases.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("→ cases.json（%d 案例）" % len(out))


if __name__ == "__main__":
    main()
