# -*- coding: utf-8 -*-
"""19_eval_neg_and_calibrate.py —— 20 口纯无漏正常钻进井真实误报评估 + 现场级低误报校准 (v8.3)

任务：
  1) 对 18_fetch_neg.py 组装的负样本井分别提取 v7 5 min 原语与 v8 1 min 因果物理原语；
  2) 在真实纯正常钻进数据（~460 h / ~19.2 井·天）上实测 v4 / v6 / v7_orig / v7_causal_fixed / v8.2 误报率，
     并逐条输出 v8.2 在正常钻进上的误报诊断表；
  3) 在「140 正样本窗 + 20 负样本井」并集上按井号严格分组做 5 折交叉验证（GroupKFold by well）：
     - A) v8.3 物理规则网格，按正常钻进误报约束 <= 0.15（严格线）与 <= 0.30（均衡线）标定 OOF 性能；
     - B) v8.3_score 非负单调物理特征逻辑融合（纯 NumPy 投影梯度求解 w >= 0），同口径 OOF 验证；
  4) 在边31-327 连续 6 天实况上验证各代表配置。

输出：neg_eval_results.json
"""
import os
import sys
import json
import time
import pickle
import statistics
import itertools
import importlib.util
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))

spec_ev = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec_ev)
spec_ev.loader.exec_module(ev)

spec_cb = importlib.util.spec_from_file_location("cb", os.path.join(HERE, "15_causal_baseline.py"))
cb = importlib.util.module_from_spec(spec_cb)
spec_cb.loader.exec_module(cb)

spec_v8 = importlib.util.spec_from_file_location("v8", os.path.join(HERE, "16_v8_physics.py"))
v8 = importlib.util.module_from_spec(spec_v8)
spec_v8.loader.exec_module(v8)

NEG_META = os.path.join(HERE, "neg_fetch_meta.json")
V8_NEG_CACHE = os.path.join(HERE, "v8_neg_cache.pkl")
V7_NEG_CACHE = os.path.join(HERE, "v7_neg_cache.pkl")
OUT_PATH = os.path.join(HERE, "neg_eval_results.json")


def build_or_load_neg_caches(force=False):
    metas = json.load(open(NEG_META, encoding="utf-8"))
    if os.path.exists(V8_NEG_CACHE) and os.path.exists(V7_NEG_CACHE) and not force:
        v8_neg = pickle.load(open(V8_NEG_CACHE, "rb"))
        v7_neg = pickle.load(open(V7_NEG_CACHE, "rb"))
        if len(v8_neg) == len(metas) and len(v7_neg) == len(metas):
            return v8_neg, v7_neg

    # 提取 v8 1-min 因果特征
    print(f"提取负样本 v8 因果特征 ({len(metas)} 口井)...", flush=True)
    v8_neg = []
    for i, m in enumerate(metas, 1):
        dj = json.load(open(m["path"], encoding="utf-8"))
        end_ms = int(dj["grid"][0]) + (int(dj["grid"][2]) - 1) * int(dj["grid"][1])
        key = f"{m['well']}/{m['date']}"
        item = v8.extract_1min_physics(dj, m["well"], key, end_ms)
        if item is not None:
            item["is_negative"] = True
            item["f82"] = v8.compute_v82_cusum(item, use_naive=False)
            v8_neg.append(item)
        print(f"  v8 neg {i}/{len(metas)}: {key}", flush=True)
    pickle.dump(v8_neg, open(V8_NEG_CACHE, "wb"), protocol=pickle.HIGHEST_PROTOCOL)

    # 提取 v7 5-min 特征（复用 09_v6.py 内核，不修改上游）
    print(f"提取负样本 v7 5 min 特征 ({len(metas)} 口井)...", flush=True)
    spec_m6 = importlib.util.spec_from_file_location("v6mod", os.path.join(HERE, "09_v6.py"))
    m6 = importlib.util.module_from_spec(spec_m6)
    spec_m6.loader.exec_module(m6)

    v7_neg = []
    for i, m in enumerate(metas, 1):
        dp = m["path"]
        dj = json.load(open(dp, encoding="utf-8"))
        sw = m6.C.StreamWell(dp)
        ok, why = m6.C.well_sane(sw)
        viable, pexcl, pstats = m6.V4.well_pools(sw, m6.V4.V4CFG)
        clean = []
        if viable:
            w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m6.KEYS)
            for k in viable:
                vs = [dd[k] for _, dd in w0 if k in dd]
                if vs and max(vs) > 0.01 and min(vs) >= -0.5:
                    clean.append(k)

        rate30 = {}
        if clean:
            try:
                sw.ensure_meta(gap_min_s=m6.V4.V4CFG["dataq_gap_min"] * 60.0,
                               jump_m3=m6.V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                               keys=list(m6.PIT_KEYS) + ["PITTOT"])
            except Exception:
                sw.gaps, sw.jumps = {}, {}
            win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, m6.KEYS)
            rec_ser, _ = m6.V4.recon_v4(sw, win_all, 0, clean, pexcl, m6.V4.V4CFG)
            bins = {}
            for t_, v_ in rec_ser:
                bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
            m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
            for j in m5:
                if j - 6 in m5:
                    rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5

        ARR, BI = m6.build_arrays(sw) if clean else (None, None)
        flow_usable, fp_typ = False, 0.0
        if ARR is not None:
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

        F = m6.features(sw, clean, (ok, why), ARR, BI, fp_typ) if clean else []
        pts = []
        for f in F:
            r30 = round(rate30.get(f["t"], 0.0) or 0.0, 2)
            ps = f.get("pstate")
            pts.append(dict(
                t=f["t"], lv_raw=int(f.get("lv_raw") or 0),
                ks=f.get("ks"), k5=f.get("k5"), sigma=f.get("sigma"),
                cum=f.get("cum15") or 0.0, dir=f.get("dirr") or "",
                cold=bool(f.get("cold")), dataq=bool(f.get("dataq")),
                rt_ops=f.get("rt_ops") or "",
                pstate=(1 if ps is True else (0 if ps is False else 2)),
                npool=int(f.get("npool") or 0), transfer=bool(f.get("transfer")),
                lost=bool(f.get("lost_return")), rate30=r30,
                ev_ext=bool(f.get("has_ev_ext")), ev_int=bool(f.get("has_ev_int")),
                gain=bool(f.get("gain")), flowpc=f.get("flowpc"),
                flow_rel=f.get("flow_rel"), spp_rel=f.get("spp_rel"),
                gas=bool(f.get("gas_rise")), persist=int(f.get("persist") or 0),
                n_inter=len(f.get("inter") or []),
            ))
        key = f"{m['well']}/{m['date']}"
        c_obj = dict(
            key=key, well=m["well"], leak_t=None, lt=sw.t1,
            n_pool=len(clean), vtotal=pstats.get("vtotal"),
            flow_usable=flow_usable, fp_typ=round(fp_typ, 3),
            t0=sw.t0, pts=pts,
        )
        v7_neg.append(c_obj)
        print(f"  v7 neg {i}/{len(metas)}: {key} (pts={len(pts)}, pool={len(clean)})", flush=True)

    ev.add_derived(v7_neg)
    pickle.dump(v7_neg, open(V7_NEG_CACHE, "wb"), protocol=pickle.HIGHEST_PROTOCOL)
    return v8_neg, v7_neg


def eval_neg_set(neg_cases, tl_fn):
    """统计纯正常钻进负样本集（跳过前 60 min 冷启动）上的误报。"""
    tot_h = 0.0
    tot_l3_evs = 0
    tot_l3_pts = 0
    tot_l2_evs = 0
    fa_wells = 0
    per_well = []
    for c in neg_cases:
        L = tl_fn(c)
        if not L:
            per_well.append(dict(key=c["key"], well=c["well"], valid_h=0.0, l3_ev=0, l3_pt=0, l2_ev=0, evs=[]))
            continue
        t_start = c["t0"] + 3600000
        t_end = L[-1]["t"]
        valid_h = max(0.0, (t_end - t_start) / 3600000.0)
        pts = [o for o in L if o["t"] >= t_start]
        l3_evs = cb.merge_l3_events(pts, gap_ms=16 * 60000)
        l2_evs = ev.events(pts, gap=16 * 60000, min_pts=2)
        l3_pt = sum(1 for o in pts if o["lv"] >= 3 and o.get("dir") == "漏")
        tot_h += valid_h
        tot_l3_evs += len(l3_evs)
        tot_l3_pts += l3_pt
        tot_l2_evs += len(l2_evs)
        if l3_evs:
            fa_wells += 1
        per_well.append(dict(
            key=c["key"], well=c["well"], valid_h=round(valid_h, 2),
            l3_ev=len(l3_evs), l3_pt=l3_pt, l2_ev=len(l2_evs), evs=l3_evs,
        ))
    return dict(
        n_wells=len(neg_cases),
        tot_h=round(tot_h, 1),
        well_days=round(tot_h / 24.0, 2),
        neg_fa_ev_per_day=round(tot_l3_evs / max(1e-9, tot_h) * 24.0, 3),
        neg_fa_pt_per_h=round(tot_l3_pts / max(1e-9, tot_h), 4),
        neg_l2_ev_per_day=round(tot_l2_evs / max(1e-9, tot_h) * 24.0, 2),
        neg_fa_wells=fa_wells,
        tot_l3_evs=tot_l3_evs,
        per_well=per_well,
    )


def diagnose_neg_false_alarms(v8_neg, cfg, label):
    print(f"\n--- 负样本误报明细诊断 [{label}] ---")
    cnt = 0
    for c in v8_neg:
        L = v8.decide_v8(c, **cfg)
        t_start = c["t0"] + 3600000
        pts = [o for o in L if o["t"] >= t_start]
        evs = cb.merge_l3_events(pts, gap_ms=16 * 60000)
        if not evs:
            continue
        f82 = c["f82"]
        for e in evs:
            cnt += 1
            m = int(np.searchsorted(c["t"], e["a"]))
            if m >= len(c["t"]):
                continue
            from datetime import datetime
            hm = datetime.fromtimestamp(e["a"] / 1000).strftime("%m-%d %H:%M")
            dur = round((e["b"] - e["a"]) / 60000.0 + 5.0, 0)
            path_tag = "PathA_lost" if (c["ev_lost"][m] and c["cum10"][m] <= -0.8) else "PathB_hyd"
            rf = round(float(c["r_flow"][m]), 2) if np.isfinite(c["r_flow"][m]) else None
            rp = round(float(c["r_spp"][m]), 2) if np.isfinite(c["r_spp"][m]) else None
            print(
                f"  #{cnt:2d} {c['well']:14s} {hm} ({dur:3.0f}m) | {path_tag:10s} | "
                f"c15={c['cum15'][m]:+5.2f} Sf={f82['sf'][m]:4.2f} Ss={f82['ss'][m]:4.2f} | "
                f"rf={str(rf):>5s} rp={str(rp):>5s} | drill={int(c['drilling'][m])} trip={int(c['tripping'][m])} trf={int(c['transfer'][m])}"
            )
    if cnt == 0:
        print("  (零误报)")


def build_well_folds(pos_cases, neg_cases, k=5):
    """按井号联合分组（同一口井的正窗与负窗必同折，绝不跨折泄漏）。"""
    wells = sorted(set(c["well"] for c in pos_cases) | set(c["well"] for c in neg_cases))
    by_w_cnt = {w: sum(1 for c in pos_cases if c["well"] == w) + sum(1 for c in neg_cases if c["well"] == w) for w in wells}
    wells_sorted = sorted(wells, key=lambda w: (-by_w_cnt[w], w))
    folds = [set() for _ in range(k)]
    fold_sizes = [0] * k
    for w in wells_sorted:
        j = min(range(k), key=lambda x: fold_sizes[x])
        folds[j].add(w)
        fold_sizes[j] += by_w_cnt[w]
    return folds


def build_score_features(c):
    """提取 5 min 决策网格上的 8 维非负物理特征矩阵 X (T x 8)、时间戳 t、门控掩码 gate_ok。"""
    f82 = c["f82"]
    M = len(c["t"])
    idxs = np.arange(0, M, 5)
    sf = f82["sf"][idxs]
    ss = f82["ss"][idxs]
    c15 = c["cum15"][idxs]
    k5s = -f82["k5"][idxs] / np.maximum(0.02, f82["sig5"][idxs])
    r30 = c["rate30"][idxs]

    # 3 min 平滑水力残差
    rf_smooth = np.zeros(len(idxs))
    rp_smooth = np.zeros(len(idxs))
    for k_i, m in enumerate(idxs):
        if c["pstate"][m] == 1 and c["pump_stable"][m] and not c["pump_trans"][m]:
            fv = c["r_flow"][max(0, m - 2):m + 1]
            fv = fv[np.isfinite(fv)]
            if fv.size:
                rf_smooth[k_i] = max(0.0, -float(np.median(fv)))
            pv = c["r_spp"][max(0, m - 2):m + 1]
            pv = pv[np.isfinite(pv)]
            if pv.size:
                # 返出正常时不信任单独立压
                f_norm = bool(c["flow_usable"][m] and fv.size and float(np.median(fv)) > -0.05)
                if not f_norm:
                    rp_smooth[k_i] = max(0.0, -float(np.median(pv)))

    lost_drop = (c["ev_lost"][idxs] & c["pump_stable"][idxs] & (c["cum10"][idxs] <= -0.5)).astype(np.float64)

    X = np.column_stack([
        np.clip(sf, 0.0, 15.0),
        np.clip(ss, 0.0, 20.0),
        np.clip(-c15, 0.0, 15.0),
        np.clip(k5s, 0.0, 30.0),
        np.clip(r30, 0.0, 60.0),
        np.clip(rf_smooth, 0.0, 1.0),
        np.clip(rp_smooth, 0.0, 1.0),
        lost_drop,
    ])
    gate_ok = (
        (c["pstate"][idxs] == 1)
        & (~c["transfer"][idxs])
        & (~c["tripping"][idxs])
        & (~c["pump_trans"][idxs])
        & (~c["dataq"][idxs])
        & (c["n_clean"][idxs] >= 2)
        & (c15 <= -0.8)
    )
    return X, c["t"][idxs], c15, gate_ok


def fit_nonneg_logistic(X, y, l2=5.0, n_iter=400, lr=0.15):
    """纯 NumPy 拟合带物理单调非负约束 (w >= 0) 的 L2 正则逻辑回归。"""
    n, d = X.shape
    mu = X.mean(axis=0)
    sd = np.maximum(1e-3, X.std(axis=0))
    Xs = (X - mu) / sd

    # 类别平衡权重，防止负样本过多压扁权重
    pos_cnt = max(1.0, float((y == 1).sum()))
    neg_cnt = max(1.0, float((y == 0).sum()))
    wt = np.where(y == 1, neg_cnt / pos_cnt, 1.0)
    wt /= wt.mean()

    w = np.full(d, 0.2, dtype=np.float64)
    b = -1.0
    for _ in range(n_iter):
        z = np.clip(Xs @ w + b, -30.0, 30.0)
        p = 1.0 / (1.0 + np.exp(-z))
        err = (p - y) * wt
        gw = (Xs.T @ err) / n + (l2 / n) * w
        gb = float(err.mean())
        w = np.maximum(0.0, w - lr * gw)
        b -= lr * gb
    return w, b, mu, sd


def score_to_timeline(X, ts, c15, gate_ok, model, tau, confirm_pts=1):
    w, b, mu, sd = model
    Xs = (X - mu) / sd
    z = np.clip(Xs @ w + b, -30.0, 30.0)
    prob = 1.0 / (1.0 + np.exp(-z))
    cand = (prob >= tau) & gate_ok
    out = []
    run = 0
    for i in range(len(ts)):
        if cand[i]:
            run += 1
        else:
            run = 0
        lv = 3 if (cand[i] and run >= confirm_pts) else (2 if gate_ok[i] and c15[i] <= -1.8 else 0)
        out.append(dict(t=int(ts[i]), lv=lv, dir=("漏" if lv >= 2 else ""), cum=float(c15[i])))
    return out


def main():
    v8_neg, v7_neg = build_or_load_neg_caches(force=False)

    # 载入正样本（140 可判读窗 + 边31-327 实况）
    pos_cache = pickle.load(open(os.path.join(HERE, "v8_cache.pkl"), "rb"))
    v8_pos = pos_cache["cases"]
    live = pos_cache["live"]
    for c in v8_pos:
        c["f82"] = v8.compute_v82_cusum(c, use_naive=False)
    live["f82"] = v8.compute_v82_cusum(live, use_naive=False)

    allc7 = [c for c in ev.load_cases() if c["pts"] and c["n_pool"] >= 2]
    ev.add_derived(allc7)
    base_rep = json.load(open(os.path.join(HERE, "causal_baseline.json"), encoding="utf-8"))
    v8_rep = json.load(open(os.path.join(HERE, "v8_results.json"), encoding="utf-8"))

    # 1. 在 20 口纯正常钻进负样本上评估全部已有模型
    print("\n" + "=" * 95)
    print(f"1. PURE NORMAL DRILLING FALSE ALARM EVALUATION ({len(v8_neg)} wells)")
    print("=" * 95)
    neg_models = {
        "v4": lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v4"]),
        "v6": lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v6"]),
        "v7_orig": lambda c: ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], **cb.V7_CFG),
        "v7_causal_fixed": lambda c: cb.levels_v7_causal(c["pts"], flow_usable=c["flow_usable"], fix_bugs=True, **cb.V7_CFG),
    }
    neg_summary = {}
    print(f"{'Model':24s} {'pos_4h%':>7s} {'pos_30m%':>8s} {'neg_FA/d':>9s} {'neg_W/20':>9s} {'neg_pt/h':>9s} {'neg_L2/d':>9s}")
    for mname, fn in neg_models.items():
        nr = eval_neg_set(v7_neg, fn)
        pr = base_rep["usable140"][mname]
        neg_summary[mname] = {k: v for k, v in nr.items() if k != "per_well"}
        print(f"{mname:24s} {pr['hit3_4h_pct']:6.1f}% {pr['hit3_30m_pct']:7.1f}% "
              f"{nr['neg_fa_ev_per_day']:9.3f} {nr['neg_fa_wells']:4d}/{nr['n_wells']:<4d} "
              f"{nr['neg_fa_pt_per_h']:9.4f} {nr['neg_l2_ev_per_day']:9.2f}")

    for mname, cfg_key, oof_key in [
        ("v8.2_lowFA", "rep_cfg_lowfa", "v8_2_lowFA"),
        ("v8.2_matchedFA", "rep_cfg_matched", "v8_2_matchedFA"),
    ]:
        cfg = v8_rep[cfg_key]
        nr = eval_neg_set(v8_neg, lambda c, _cfg=cfg: v8.decide_v8(c, **_cfg))
        pr = v8_rep["v8_2_oof"]["usable140"][oof_key]
        neg_summary[mname] = {k: v for k, v in nr.items() if k != "per_well"}
        print(f"{mname:24s} {pr['hit3_4h_pct']:6.1f}% {pr['hit3_30m_pct']:7.1f}% "
              f"{nr['neg_fa_ev_per_day']:9.3f} {nr['neg_fa_wells']:4d}/{nr['n_wells']:<4d} "
              f"{nr['neg_fa_pt_per_h']:9.4f} {nr['neg_l2_ev_per_day']:9.2f}")

    diagnose_neg_false_alarms(v8_neg, v8_rep["rep_cfg_matched"], "v8.2_matchedFA")
    diagnose_neg_false_alarms(v8_neg, v8_rep["rep_cfg_lowfa"], "v8.2_lowFA")

    # 2. 按井严格联合分组 5 折交叉验证（140 正窗 + 20 负井）
    folds = build_well_folds(v8_pos, v8_neg, k=5)
    pos_idx = {c["key"]: i for i, c in enumerate(v8_pos)}
    neg_idx = {c["key"]: i for i, c in enumerate(v8_neg)}

    # 2A) v8.3 物理规则网格（覆盖高阈值/长确认/低误报区）
    grid = dict(
        H_fast=[2.2, 2.8, 3.5, 4.5],
        H_slow=[3.0, 4.0, 5.0],
        cum_min=[2.0, 2.5, 3.0],
        flow_th=[-0.12, -0.15, -0.18, -0.22],
        spp_th=[-0.12, -0.16, -0.20],
        confirm_pts=[1, 2, 3],
        lost_pts=[1, 2],
    )
    keys = list(grid.keys())
    combos = [dict(zip(keys, v)) for v in itertools.product(*[grid[k] for k in keys])]
    print(f"\n预计算 v8.3 物理规则网格 ({len(combos)} 组合 × {len(v8_pos)}正 + {len(v8_neg)}负)...", flush=True)

    hyd_pos = {}
    hyd_neg = {}
    for ft, st_ in itertools.product(grid["flow_th"], grid["spp_th"]):
        hyd_pos[(ft, st_)] = {c["key"]: v8.compute_hyd_now(c, flow_th=ft, spp_th=st_) for c in v8_pos}
        hyd_neg[(ft, st_)] = {c["key"]: v8.compute_hyd_now(c, flow_th=ft, spp_th=st_) for c in v8_neg}

    t0 = time.time()
    grid_res = []
    for ci, cfg in enumerate(combos, 1):
        hp = hyd_pos[(cfg["flow_th"], cfg["spp_th"])]
        hn = hyd_neg[(cfg["flow_th"], cfg["spp_th"])]
        pr = v8.eval_v8_cases(v8_pos, hyd_cache=hp, **cfg)["per_case"]
        nr = eval_neg_set(v8_neg, lambda c, _hn=hn, _cfg=cfg: v8.decide_v8(c, _hyd_now=_hn[c["key"]], **_cfg))["per_well"]
        grid_res.append((cfg, pr, nr))
        if ci % 432 == 0 or ci == len(combos):
            print(f"  grid {ci}/{len(combos)} ({time.time() - t0:.1f}s)", flush=True)

    def run_v83_rules_cv(max_neg_fa_d, name):
        oof_pos_tls = [None] * len(v8_pos)
        oof_neg_tls = [None] * len(v8_neg)
        chosen = []
        for fwells in folds:
            tr_pos = [i for i, c in enumerate(v8_pos) if c["well"] not in fwells]
            va_pos = [i for i, c in enumerate(v8_pos) if c["well"] in fwells]
            tr_neg = [i for i, c in enumerate(v8_neg) if c["well"] not in fwells]
            va_neg = [i for i, c in enumerate(v8_neg) if c["well"] in fwells]

            best = None
            for cfg, pr, nr in grid_res:
                neg_ev = sum(nr[i]["l3_ev"] for i in tr_neg)
                neg_h = sum(nr[i]["valid_h"] for i in tr_neg)
                neg_fa_d = neg_ev / max(1e-9, neg_h) * 24.0
                bg_ev = sum(pr[i]["bg_ev"] for i in tr_pos)
                bg_h = sum(pr[i]["bg_h"] for i in tr_pos)
                bg_fa_d = bg_ev / max(1e-9, bg_h) * 24.0
                h30 = sum(1 for i in tr_pos if pr[i]["hit3_30m"]) / len(tr_pos)
                h4h = sum(1 for i in tr_pos if pr[i]["hit3_4h"]) / len(tr_pos)
                if neg_fa_d <= max_neg_fa_d:
                    score = (h4h + 0.5 * h30, -neg_fa_d, -bg_fa_d)
                    if best is None or score > best[0]:
                        best = (score, cfg)
            if best is None:
                best_fb = min(
                    grid_res,
                    key=lambda x: (
                        sum(x[2][i]["l3_ev"] for i in tr_neg) / max(1e-9, sum(x[2][i]["valid_h"] for i in tr_neg)),
                        -sum(1 for i in tr_pos if x[1][i]["hit3_4h"]),
                    ),
                )
                best = ((0.0,), best_fb[0])
            csel = best[1]
            chosen.append(csel)
            for i in va_pos:
                oof_pos_tls[i] = v8.decide_v8(v8_pos[i], **csel)
            for i in va_neg:
                oof_neg_tls[i] = v8.decide_v8(v8_neg[i], **csel)

        pm = cb.eval_strict(v8_pos, lambda c: oof_pos_tls[pos_idx[c["key"]]])
        nm = eval_neg_set(v8_neg, lambda c: oof_neg_tls[neg_idx[c["key"]]])
        rep_cfg = {k: statistics.median_low([x[k] for x in chosen]) for k in chosen[0]}
        return pm, nm, rep_cfg, chosen

    pm_strict, nm_strict, cfg_strict, ch_strict = run_v83_rules_cv(0.15, "v8.3_rules_strict")
    pm_bal, nm_bal, cfg_bal, ch_bal = run_v83_rules_cv(0.30, "v8.3_rules_balanced")

    # 2B) v8.3_score 非负单调特征融合（纯 NumPy，折内训练与阈值标定）
    pos_sf = [build_score_features(c) for c in v8_pos]
    neg_sf = [build_score_features(c) for c in v8_neg]

    def run_v83_score_cv(max_neg_fa_d, name):
        oof_pos_tls = [None] * len(v8_pos)
        oof_neg_tls = [None] * len(v8_neg)
        fold_models = []
        fold_taus = []
        for fwells in folds:
            tr_pos = [i for i, c in enumerate(v8_pos) if c["well"] not in fwells]
            va_pos = [i for i, c in enumerate(v8_pos) if c["well"] in fwells]
            tr_neg = [i for i, c in enumerate(v8_neg) if c["well"] not in fwells]
            va_neg = [i for i, c in enumerate(v8_neg) if c["well"] in fwells]

            X_tr_list, y_tr_list = [], []
            for i in tr_pos:
                c = v8_pos[i]
                X, ts, c15, gok = pos_sf[i]
                lt = c["lt"]
                bg0 = c["t0"] + 3600000
                m_pos = gok & (ts >= lt - 30 * 60000) & (ts <= lt + 60 * 60000) & (c15 <= -1.0)
                m_bg = gok & (ts >= bg0) & (ts < lt - 150 * 60000)
                if m_pos.any():
                    X_tr_list.append(X[m_pos])
                    y_tr_list.append(np.ones(int(m_pos.sum())))
                if m_bg.any():
                    X_tr_list.append(X[m_bg])
                    y_tr_list.append(np.zeros(int(m_bg.sum())))
            for i in tr_neg:
                c = v8_neg[i]
                X, ts, c15, gok = neg_sf[i]
                m_neg = gok & (ts >= c["t0"] + 3600000)
                if m_neg.any():
                    X_tr_list.append(X[m_neg])
                    y_tr_list.append(np.zeros(int(m_neg.sum())))

            X_tr = np.vstack(X_tr_list)
            y_tr = np.concatenate(y_tr_list)
            model = fit_nonneg_logistic(X_tr, y_tr, l2=10.0, n_iter=450, lr=0.15)
            fold_models.append(model)

            # 在训练折内网格搜寻 (tau, confirm_pts)
            tr_pos_cases = [v8_pos[i] for i in tr_pos]
            tr_neg_cases = [v8_neg[i] for i in tr_neg]
            best = None
            for tau in np.linspace(0.55, 0.92, 16):
                for cp in (1, 2):
                    tl_p = {v8_pos[i]["key"]: score_to_timeline(*pos_sf[i], model, float(tau), cp) for i in tr_pos}
                    tl_n = {v8_neg[i]["key"]: score_to_timeline(*neg_sf[i], model, float(tau), cp) for i in tr_neg}
                    nr_tr = eval_neg_set(tr_neg_cases, lambda c: tl_n[c["key"]])
                    if nr_tr["neg_fa_ev_per_day"] <= max_neg_fa_d:
                        pm_tr = cb.eval_strict(tr_pos_cases, lambda c: tl_p[c["key"]])
                        sc = (pm_tr["hit3_4h_pct"] + 0.5 * pm_tr["hit3_30m_pct"], -nr_tr["neg_fa_ev_per_day"])
                        if best is None or sc > best[0]:
                            best = (sc, (float(tau), cp))
            if best is None:
                best = ((0.0,), (0.90, 2))
            tau_sel, cp_sel = best[1]
            fold_taus.append((tau_sel, cp_sel))

            for i in va_pos:
                oof_pos_tls[i] = score_to_timeline(*pos_sf[i], model, tau_sel, cp_sel)
            for i in va_neg:
                oof_neg_tls[i] = score_to_timeline(*neg_sf[i], model, tau_sel, cp_sel)

        pm = cb.eval_strict(v8_pos, lambda c: oof_pos_tls[pos_idx[c["key"]]])
        nm = eval_neg_set(v8_neg, lambda c: oof_neg_tls[neg_idx[c["key"]]])
        # 代表线性模型：取折平均参数
        w_avg = np.mean([m[0] for m in fold_models], axis=0)
        b_avg = float(np.mean([m[1] for m in fold_models]))
        mu_avg = np.mean([m[2] for m in fold_models], axis=0)
        sd_avg = np.mean([m[3] for m in fold_models], axis=0)
        tau_med = float(statistics.median([t[0] for t in fold_taus]))
        cp_med = int(statistics.median_low([t[1] for t in fold_taus]))
        return pm, nm, dict(w=w_avg.round(4).tolist(), b=round(b_avg, 4), tau=round(tau_med, 3), confirm_pts=cp_med), (w_avg, b_avg, mu_avg, sd_avg, tau_med, cp_med)

    pm_sc_strict, nm_sc_strict, sc_info_strict, sc_mdl_strict = run_v83_score_cv(0.15, "v8.3_score_strict")
    pm_sc_bal, nm_sc_bal, sc_info_bal, sc_mdl_bal = run_v83_score_cv(0.30, "v8.3_score_balanced")

    # 3. 边31-327 连续实况对照
    live_sf = build_score_features(live)
    live_res = dict(
        v8_3_rules_strict=v8.eval_live_case(live, cfg_strict),
        v8_3_rules_balanced=v8.eval_live_case(live, cfg_bal),
    )
    for sname, mdl in [("v8_3_score_strict", sc_mdl_strict), ("v8_3_score_balanced", sc_mdl_bal)]:
        w_, b_, mu_, sd_, tau_, cp_ = mdl
        Ll = score_to_timeline(*live_sf, (w_, b_, mu_, sd_), tau_, cp_)
        lt = live["lt"]
        l3_pre30 = [o for o in Ll if o["t"] < lt - 30 * 60000 and o["lv"] >= 3]
        l3_pre60 = [o for o in Ll if o["t"] < lt - 60 * 60000 and o["lv"] >= 3]
        l3_inw = [o["t"] for o in Ll if lt - 90 * 60000 <= o["t"] <= lt + 4 * 3600000 and o["lv"] >= 3]
        first = min(l3_inw, default=None)
        live_res[sname] = dict(
            pre30_l3_evs=len(cb.merge_l3_events(l3_pre30)),
            pre60_l3_evs=len(cb.merge_l3_events(l3_pre60)),
            first_l3_lead_min=round((lt - first) / 60000.0, 1) if first else None,
            total_l3_pts=sum(1 for o in Ll if o["lv"] >= 3),
        )

    # 4. 汇总输出
    print("\n" + "=" * 105)
    print("FIELD-GRADE COMPARISON: 140 POSITIVE WINDOWS (OOF) + 20 NORMAL-DRILLING NEGATIVE WELLS")
    print("=" * 105)
    hdr = f"{'Model':26s} {'pos_4h%':>7s} {'pos_60m%':>8s} {'pos_30m%':>8s} {'leadMed':>7s} {'neg_FA/d':>9s} {'neg_W/20':>9s} {'neg_L2/d':>9s}"
    print(hdr)
    rows_out = {}
    for mname in ("v4", "v6", "v7_orig", "v7_causal_fixed"):
        pr = base_rep["usable140"][mname]
        nr = neg_summary[mname]
        rows_out[mname] = dict(pos=pr, neg=nr)
        print(f"{mname:26s} {pr['hit3_4h_pct']:6.1f}% {pr['hit3_60m_pct']:7.1f}% {pr['hit3_30m_pct']:7.1f}% "
              f"{str(pr['lead_true_med']):>7s} {nr['neg_fa_ev_per_day']:9.3f} {nr['neg_fa_wells']:4d}/{nr['n_wells']:<4d} {nr['neg_l2_ev_per_day']:9.2f}")

    for mname, oof_k in [("v8.2_lowFA", "v8_2_lowFA"), ("v8.2_matchedFA", "v8_2_matchedFA")]:
        pr = v8_rep["v8_2_oof"]["usable140"][oof_k]
        nr = neg_summary[mname]
        rows_out[mname] = dict(pos=pr, neg=nr)
        print(f"{mname:26s} {pr['hit3_4h_pct']:6.1f}% {pr['hit3_60m_pct']:7.1f}% {pr['hit3_30m_pct']:7.1f}% "
              f"{str(pr['lead_true_med']):>7s} {nr['neg_fa_ev_per_day']:9.3f} {nr['neg_fa_wells']:4d}/{nr['n_wells']:<4d} {nr['neg_l2_ev_per_day']:9.2f}")

    for mname, pm, nm in [
        ("v8.3_rules_strict(OOF)", pm_strict, nm_strict),
        ("v8.3_rules_bal(OOF)", pm_bal, nm_bal),
        ("v8.3_score_strict(OOF)", pm_sc_strict, nm_sc_strict),
        ("v8.3_score_bal(OOF)", pm_sc_bal, nm_sc_bal),
    ]:
        pm_s = {k: v for k, v in pm.items() if k != "per_case"}
        nm_s = {k: v for k, v in nm.items() if k != "per_well"}
        rows_out[mname] = dict(pos=pm_s, neg=nm_s)
        print(f"{mname:26s} {pm_s['hit3_4h_pct']:6.1f}% {pm_s['hit3_60m_pct']:7.1f}% {pm_s['hit3_30m_pct']:7.1f}% "
              f"{str(pm_s['lead_true_med']):>7s} {nm_s['neg_fa_ev_per_day']:9.3f} {nm_s['neg_fa_wells']:4d}/{nm_s['n_wells']:<4d} {nm_s['neg_l2_ev_per_day']:9.2f}")

    print("\n--- Representative v8.3 Configs & Score Weights ---")
    print("v8.3_rules_strict  :", cfg_strict)
    print("v8.3_rules_balanced:", cfg_bal)
    print("v8.3_score_strict  :", sc_info_strict)
    print("v8.3_score_balanced:", sc_info_bal)
    print("\n--- Live Case 边31-327 ---")
    for k, v in live_res.items():
        print(f"  {k:22s}: {v}")

    out_obj = dict(
        models=rows_out,
        rep_cfg_strict=cfg_strict,
        rep_cfg_balanced=cfg_bal,
        score_info=dict(strict=sc_info_strict, balanced=sc_info_bal),
        live=live_res,
    )
    json.dump(out_obj, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
