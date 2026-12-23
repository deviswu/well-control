# -*- coding: utf-8 -*-
"""07_build_feats.py —— 为 v2–v5 融合（v7）构建统一「判据原语」缓存

对 191 个 12 h 窗口各跑一遍特征提取（复用 09_v6.py 的 features()），
把与规则无关的原语落盘为 feats7.json，后续不同规则集只在这份缓存上重算，
避免反复解压 5 s 网格数据。

输出 feats7.json 结构：
{
  "schema": [字段名...],
  "cases": {
     "井/时间": {"well":.., "leak_t":.., "lt":.., "n_pool":.., "vtotal":..,
                 "flow_usable":.., "fp_typ":.., "rows": [[...], ...]}
  }
}
"""
import os, sys, json, time, importlib.util, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

spec = importlib.util.spec_from_file_location("v6mod", os.path.join(HERE, "09_v6.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

SCHEMA = ["t", "lv_raw", "ks", "k5", "sigma", "cum15", "dir", "cold", "dataq",
          "rt_ops", "pstate", "npool", "transfer", "lost_return", "rate30",
          "ev_ext", "ev_int", "gain", "flowpc", "flow_rel", "spp_rel", "gas_rise",
          "persist", "n_inter"]

OUT = os.path.join(HERE, "feats7.json")


def jobs_list():
    js = []
    for w in sorted(os.listdir(m.WELLS_DIR)):
        wd = os.path.join(m.WELLS_DIR, w)
        if not os.path.isdir(wd):
            continue
        for r in sorted(os.listdir(wd)):
            d = os.path.join(wd, r)
            if os.path.exists(os.path.join(d, "data.json")):
                js.append((d, w, r))
    return js


def extract(d, w, r):
    meta = json.load(open(os.path.join(d, "data.json"), encoding="utf-8"))
    lt = m.ts(meta["leak_t"])
    sw = m.C.StreamWell(os.path.join(d, "data.json"))
    ok, why = m.C.well_sane(sw)
    viable, pexcl, pstats = m.V4.well_pools(sw, m.V4.V4CFG)
    clean = []
    if viable:
        w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m.KEYS)
        for k in viable:
            vs = [dd[k] for _, dd in w0 if k in dd]
            if vs and max(vs) > 0.01 and min(vs) >= -0.5:
                clean.append(k)

    # 30 min 窗漏速（m³/h）
    rate30 = {}
    if clean:
        try:
            sw.ensure_meta(gap_min_s=m.V4.V4CFG["dataq_gap_min"] * 60.0,
                           jump_m3=m.V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                           keys=list(m.PIT_KEYS) + ["PITTOT"])
        except Exception:
            sw.gaps, sw.jumps = {}, {}
        win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, m.KEYS)
        rec_ser, _ = m.V4.recon_v4(sw, win_all, 0, clean, pexcl, m.V4.V4CFG)
        bins = {}
        for t_, v_ in rec_ser:
            bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
        m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
        for j in m5:
            if j - 6 in m5:
                rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5

    ARR, BI = m.build_arrays(sw) if clean else (None, None)

    # 出口返出率通道可用性
    flow_usable, fp_typ = False, 0.0
    if ARR is not None:
        import numpy as np
        pu = np.zeros(sw.n)
        for pk in ("PUMP1", "PUMP2", "PUMP3"):
            if pk in ARR:
                pu = np.fmax(pu, np.nan_to_num(ARR[pk], nan=0.0))
        fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
        fpv = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
        pump_mask = (pu > 0.05) | (fi > 1e-3)
        n_pump = int(pump_mask.sum())
        n_fp = int((pump_mask & (fpv > 0.02)).sum())
        flow_usable = bool(n_pump > 60 and n_fp / max(1, n_pump) > 0.5)
        if n_pump > 0:
            fp_typ = float(np.median(fpv[pump_mask]))

    F = m.features(sw, clean, (ok, why), ARR, BI, fp_typ) if clean else []
    for f in F:
        f["rate30"] = round(rate30.get(f["t"], 0.0) or 0.0, 2)

    rows = []
    for f in F:
        ps = f.get("pstate")
        rows.append([
            f["t"], int(f.get("lv_raw") or 0), r4(f.get("ks")), r4(f.get("k5")),
            r4(f.get("sigma")), r4(f.get("cum15")), f.get("dirr") or "",
            1 if f.get("cold") else 0, 1 if f.get("dataq") else 0,
            f.get("rt_ops") or "", (1 if ps is True else (0 if ps is False else 2)),
            int(f.get("npool") or 0), 1 if f.get("transfer") else 0,
            1 if f.get("lost_return") else 0, r3(f.get("rate30")),
            1 if f.get("has_ev_ext") else 0, 1 if f.get("has_ev_int") else 0,
            1 if f.get("gain") else 0, r4(f.get("flowpc")), r4(f.get("flow_rel")),
            r4(f.get("spp_rel")), 1 if f.get("gas_rise") else 0,
            int(f.get("persist") or 0), len(f.get("inter") or []),
        ])
    return dict(well=w, folder=r, leak_t=meta["leak_t"], lt=lt, n_pool=len(clean),
                vtotal=pstats.get("vtotal"), flow_usable=flow_usable,
                fp_typ=round(fp_typ, 3), rows=rows)


def r3(v):
    return None if v is None else round(float(v), 3)


def r4(v):
    return None if v is None else round(float(v), 4)


def main():
    old = {}
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding="utf-8")).get("cases", {})
        except Exception:
            old = {}
    js = jobs_list()
    print("窗口 %d 个，已缓存 %d" % (len(js), len(old)), flush=True)
    t_all = time.time()
    for i, (d, w, r) in enumerate(js, 1):
        key = "%s/%s" % (w, r)
        if key in old:
            continue
        try:
            old[key] = extract(d, w, r)
        except Exception as e:
            print("× %s %s: %s" % (key, type(e).__name__, e), flush=True)
            continue
        if i % 10 == 0:
            json.dump({"schema": SCHEMA, "cases": old}, open(OUT, "w", encoding="utf-8"),
                      ensure_ascii=False)
            print("[%3d/%3d] %-18s 用时 %.0fs" % (i, len(js), key, time.time() - t_all), flush=True)
    json.dump({"schema": SCHEMA, "cases": old}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    n = len(old)
    tot = sum(len(c["rows"]) for c in old.values())
    print("→ feats7.json：%d 窗口、%d 判读点，总用时 %.0fs" % (n, tot, time.time() - t_all))


if __name__ == "__main__":
    main()
