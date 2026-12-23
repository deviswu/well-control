# -*- coding: utf-8 -*-
"""22_eval_v84.py —— 真实井径消融 + v8.4 单调物理融合 + 非泄漏计划工况门控验证

实验：
  A) 井径补偿消融：在固定规则 (v8.2) 与单调评分 (v8.3) 上对比 dV_naive vs dV_fixed30 vs dV_exact；
  B) v8.4_score（仅传感器 + 真实井眼几何，零日报依赖）：10 维非负单调物理特征，按井号严格 5 折交叉验证；
  C) v8.4_score + ops_gate：叠加非泄漏计划工况门控（承压试验封顶二级，固井/配浆/测井提高门槛）。

输出：v84_results.json
"""
import os
import sys
import json
import pickle
import statistics
import importlib.util
from datetime import datetime
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))

spec_cb = importlib.util.spec_from_file_location("cb", os.path.join(HERE, "15_causal_baseline.py"))
cb = importlib.util.module_from_spec(spec_cb)
spec_cb.loader.exec_module(cb)

spec_v8 = importlib.util.spec_from_file_location("v8", os.path.join(HERE, "16_v8_physics.py"))
v8 = importlib.util.module_from_spec(spec_v8)
spec_v8.loader.exec_module(v8)

spec_neg = importlib.util.spec_from_file_location("neg", os.path.join(HERE, "19_eval_neg_and_calibrate.py"))
neg_mod = importlib.util.module_from_spec(spec_neg)
spec_neg.loader.exec_module(neg_mod)

CACHE_PATH = os.path.join(HERE, "v84_cache.pkl")
OUT_PATH = os.path.join(HERE, "v84_results.json")

FEAT_NAMES = [
    "S_fast", "S_slow", "-cum15", "-k5/sig5", "rate30",
    "-r_flow", "-r_spp", "lost_drop", "joint_flow", "pool_agree",
]


def cusum_on_dv(c, dv_key):
    """基于指定净增量序列（dV_exact / dV_fixed30 / dV_naive）计算严格因果 CUSUM。"""
    tmp = dict(
        dV_net=c[dv_key],
        dV_naive=c[dv_key],
        dataq=c["dataq"],
        transfer=c["transfer"],
        tripping=c["tripping"],
        pump_trans=c["pump_trans"],
    )
    return v8.compute_v82_cusum(tmp, use_naive=False)


def build_v84_features(c, mode="exact"):
    """mode: 'exact' | 'fixed30' | 'naive'"""
    if mode == "exact":
        f82 = c["f_ex"]
        c10 = c["cum10_ex"]
        c15 = c["cum15_ex"]
        r30 = c["rate30_ex"]
    elif mode == "fixed30":
        f82 = c["f_fx"]
        c10 = c["cum10_fx"]
        c15 = c["cum15_fx"]
        r30 = c["rate30_fx"]
    else:
        f82 = c["f_nv"]
        c10 = c["cum10_nv"]
        c15 = c["cum15_nv"]
        r30 = c["rate30_nv"]

    M = len(c["t"])
    idxs = np.arange(0, M, 5)
    sf = f82["sf"][idxs]
    ss = f82["ss"][idxs]
    c15_s = c15[idxs]
    k5s = -f82["k5"][idxs] / np.maximum(0.02, f82["sig5"][idxs])
    r30_s = r30[idxs]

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
                f_norm = bool(c["flow_usable"][m] and fv.size and float(np.median(fv)) > -0.05)
                if not f_norm:
                    rp_smooth[k_i] = max(0.0, -float(np.median(pv)))

    lost_drop = (c["ev_lost"][idxs] & c["pump_stable"][idxs] & (c10[idxs] <= -0.5)).astype(np.float64)
    joint_flow = np.minimum(1.0, sf * 0.0 + ss / 3.0) * rf_smooth
    pa = np.clip(c["pool_agree"][idxs], 0.0, 1.0)
    ops = c["ops_flag"][idxs]

    X = np.column_stack([
        np.clip(sf, 0.0, 15.0),
        np.clip(ss, 0.0, 20.0),
        np.clip(-c15_s, 0.0, 15.0),
        np.clip(k5s, 0.0, 30.0),
        np.clip(r30_s, 0.0, 60.0),
        np.clip(rf_smooth, 0.0, 1.0),
        np.clip(rp_smooth, 0.0, 1.0),
        lost_drop,
        np.clip(joint_flow, 0.0, 1.0),
        pa,
    ])
    gate_ok = (
        (c["pstate"][idxs] == 1)
        & (~c["transfer"][idxs])
        & (~c["tripping"][idxs])
        & (~c["pump_trans"][idxs])
        & (~c["dataq"][idxs])
        & (c["n_clean"][idxs] >= 2)
        & (c15_s <= -0.8)
    )
    return X, c["t"][idxs], c15_s, gate_ok, ops


def score_to_timeline_v84(X, ts, c15, gate_ok, ops, model, tau, confirm_pts=1, use_ops_gate=False):
    w, b, mu, sd = model
    Xs = (X - mu) / sd
    z = np.clip(Xs @ w + b, -30.0, 30.0)
    prob = 1.0 / (1.0 + np.exp(-z))

    out = []
    run = 0
    for i in range(len(ts)):
        g = bool(gate_ok[i])
        op = int(ops[i]) if use_ops_gate else 0
        if not g:
            run = 0
            out.append(dict(t=int(ts[i]), lv=0, dir="", cum=float(c15[i]), prob=float(prob[i]), op=op))
            continue

        if op == 2:
            # 计划承压/试压期：封顶二级，防止误发三级报警
            run = 0
            lv = 2 if prob[i] >= tau else 0
            out.append(dict(t=int(ts[i]), lv=lv, dir=("漏" if lv >= 2 else ""), cum=float(c15[i]), prob=float(prob[i]), op=op))
            continue

        tau_eff = min(0.98, tau + 0.05) if op == 1 else tau
        req_pts = (confirm_pts + 1) if op == 1 else confirm_pts

        if prob[i] >= tau_eff:
            run += 1
        else:
            run = 0

        if run >= req_pts:
            lv = 3
        elif c15[i] <= -1.8:
            lv = 2
        else:
            lv = 0
        out.append(dict(t=int(ts[i]), lv=lv, dir=("漏" if lv >= 2 else ""), cum=float(c15[i]), prob=float(prob[i]), op=op))
    return out


def eval_rules_mode(pos, neg, mode="exact"):
    """用固定 v8.2 代表配置对比不同井径补偿口径的直接影响。"""
    def run_one(c):
        dummy_e5 = np.zeros(len(c["t"]), dtype=bool)
        if mode == "exact":
            c_view = dict(c, f82=c["f_ex"], cum10=c["cum10_ex"], cum15=c["cum15_ex"], rate30=c["rate30_ex"], ev_ext_5m=dummy_e5)
        elif mode == "fixed30":
            c_view = dict(c, f82=c["f_fx"], cum10=c["cum10_fx"], cum15=c["cum15_fx"], rate30=c["rate30_fx"], ev_ext_5m=dummy_e5)
        else:
            c_view = dict(c, f82=c["f_nv"], cum10=c["cum10_nv"], cum15=c["cum15_nv"], rate30=c["rate30_nv"], ev_ext_5m=dummy_e5)
        return v8.decide_v8(c_view, H_fast=2.5, H_slow=3.5, cum_min=2.2, flow_th=-0.14, spp_th=-0.14, confirm_pts=1, lost_pts=1)

    pm = cb.eval_strict(pos, run_one)
    nm = neg_mod.eval_neg_set(neg, run_one)
    return {k: v for k, v in pm.items() if k != "per_case"}, {k: v for k, v in nm.items() if k != "per_well"}


def main():
    cache = pickle.load(open(CACHE_PATH, "rb"))
    pos = cache["pos"]
    neg = cache["neg"]
    live = cache["live"]

    for c in pos + neg + [live]:
        c["f_ex"] = cusum_on_dv(c, "dV_exact")
        c["f_fx"] = cusum_on_dv(c, "dV_fixed30")
        c["f_nv"] = cusum_on_dv(c, "dV_naive")

    # ── 实验 A：真实井径补偿消融 ──
    print("=" * 95)
    print("A. HOLE-SIZE VOLUME COMPENSATION ABLATION (140 POS + 20 NEG, FIXED v8.2 CONFIG)")
    print("=" * 95)
    ablation_geom = {}
    for mode in ("naive", "fixed30", "exact"):
        pm, nm = eval_rules_mode(pos, neg, mode=mode)
        ablation_geom[mode] = dict(pos=pm, neg=nm)
        print(f"  {mode:10s} | pos 4h={pm['hit3_4h_pct']:5.1f}% 30m={pm['hit3_30m_pct']:5.1f}% FA_bg/d={pm['fa_bg_ev_per_day']:4.2f} "
              f"| neg_FA/d={nm['neg_fa_ev_per_day']:5.3f} ({nm['neg_fa_wells']}/20) neg_L2/d={nm['neg_l2_ev_per_day']:4.2f}")

    # ── 准备 5 折联合井号分组 ──
    folds = neg_mod.build_well_folds(pos, neg, k=5)
    pos_idx = {c["key"]: i for i, c in enumerate(pos)}
    neg_idx = {c["key"]: i for i, c in enumerate(neg)}

    pos_sf_ex = [build_v84_features(c, mode="exact") for c in pos]
    neg_sf_ex = [build_v84_features(c, mode="exact") for c in neg]
    pos_sf_fx = [build_v84_features(c, mode="fixed30") for c in pos]
    neg_sf_fx = [build_v84_features(c, mode="fixed30") for c in neg]
    live_sf_ex = build_v84_features(live, mode="exact")

    def run_score_cv(pos_sf, neg_sf, max_neg_fa_d, use_ops_gate, name):
        oof_pos_tls = [None] * len(pos)
        oof_neg_tls = [None] * len(neg)
        fold_models = []
        fold_choices = []

        for fwells in folds:
            tr_pos = [i for i, c in enumerate(pos) if c["well"] not in fwells]
            va_pos = [i for i, c in enumerate(pos) if c["well"] in fwells]
            tr_neg = [i for i, c in enumerate(neg) if c["well"] not in fwells]
            va_neg = [i for i, c in enumerate(neg) if c["well"] in fwells]

            X_tr_list, y_tr_list = [], []
            for i in tr_pos:
                c = pos[i]
                X, ts, c15, gok, ops = pos_sf[i]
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
                c = neg[i]
                X, ts, c15, gok, ops = neg_sf[i]
                m_neg = gok & (ts >= c["t0"] + 3600000)
                if m_neg.any():
                    X_tr_list.append(X[m_neg])
                    y_tr_list.append(np.zeros(int(m_neg.sum())))

            X_tr = np.vstack(X_tr_list)
            y_tr = np.concatenate(y_tr_list)

            tr_pos_cases = [pos[i] for i in tr_pos]
            tr_neg_cases = [neg[i] for i in tr_neg]
            best = None
            best_mdl = None
            for l2 in (5.0, 20.0):
                mdl = neg_mod.fit_nonneg_logistic(X_tr, y_tr, l2=l2, n_iter=450, lr=0.15)
                for tau in np.linspace(0.55, 0.94, 14):
                    for cp in (1, 2):
                        tl_p = {pos[i]["key"]: score_to_timeline_v84(*pos_sf[i], mdl, float(tau), cp, use_ops_gate) for i in tr_pos}
                        tl_n = {neg[i]["key"]: score_to_timeline_v84(*neg_sf[i], mdl, float(tau), cp, use_ops_gate) for i in tr_neg}
                        nr_tr = neg_mod.eval_neg_set(tr_neg_cases, lambda c: tl_n[c["key"]])
                        if nr_tr["neg_fa_ev_per_day"] <= max_neg_fa_d:
                            pm_tr = cb.eval_strict(tr_pos_cases, lambda c: tl_p[c["key"]])
                            sc = (pm_tr["hit3_4h_pct"] + 0.5 * pm_tr["hit3_30m_pct"], -nr_tr["neg_fa_ev_per_day"])
                            if best is None or sc > best[0]:
                                best = (sc, (l2, float(tau), cp))
                                best_mdl = mdl
            if best is None:
                best_mdl = neg_mod.fit_nonneg_logistic(X_tr, y_tr, l2=10.0, n_iter=450, lr=0.15)
                best = ((0.0,), (10.0, 0.90, 2))

            l2_sel, tau_sel, cp_sel = best[1]
            fold_models.append(best_mdl)
            fold_choices.append(best[1])

            for i in va_pos:
                oof_pos_tls[i] = score_to_timeline_v84(*pos_sf[i], best_mdl, tau_sel, cp_sel, use_ops_gate)
            for i in va_neg:
                oof_neg_tls[i] = score_to_timeline_v84(*neg_sf[i], best_mdl, tau_sel, cp_sel, use_ops_gate)

        pm = cb.eval_strict(pos, lambda c: oof_pos_tls[pos_idx[c["key"]]])
        nm = neg_mod.eval_neg_set(neg, lambda c: oof_neg_tls[neg_idx[c["key"]]])
        w_avg = np.mean([m[0] for m in fold_models], axis=0)
        b_avg = float(np.mean([m[1] for m in fold_models]))
        mu_avg = np.mean([m[2] for m in fold_models], axis=0)
        sd_avg = np.mean([m[3] for m in fold_models], axis=0)
        tau_med = float(statistics.median([t[1] for t in fold_choices]))
        cp_med = int(statistics.median_low([t[2] for t in fold_choices]))
        return pm, nm, oof_neg_tls, (w_avg, b_avg, mu_avg, sd_avg, tau_med, cp_med)

    pm_84_s, nm_84_s, neg_tls_84s, mdl_84s = run_score_cv(pos_sf_ex, neg_sf_ex, 0.15, False, "v8.4_strict")
    pm_84_b, nm_84_b, neg_tls_84b, mdl_84b = run_score_cv(pos_sf_ex, neg_sf_ex, 0.30, False, "v8.4_bal")
    pm_84o_s, nm_84o_s, neg_tls_84os, mdl_84os = run_score_cv(pos_sf_ex, neg_sf_ex, 0.15, True, "v8.4_ops_strict")
    pm_84o_b, nm_84o_b, neg_tls_84ob, mdl_84ob = run_score_cv(pos_sf_ex, neg_sf_ex, 0.30, True, "v8.4_ops_bal")

    # 额外对照：同 10 特征但用 fixed30 替代 exact 井径
    pm_fx_s, nm_fx_s, _, _ = run_score_cv(pos_sf_fx, neg_sf_fx, 0.15, False, "v8.4_fixed30_strict")

    # 边31-327 连续实况对照
    live_res = {}
    for label, mdl, use_ops in [
        ("v8.4_strict", mdl_84s, False),
        ("v8.4_bal", mdl_84b, False),
        ("v8.4_ops_strict", mdl_84os, True),
        ("v8.4_ops_bal", mdl_84ob, True),
    ]:
        w_, b_, mu_, sd_, tau_, cp_ = mdl
        Ll = score_to_timeline_v84(*live_sf_ex, (w_, b_, mu_, sd_), tau_, cp_, use_ops)
        lt = live["lt"]
        l3_pre30 = [o for o in Ll if o["t"] < lt - 30 * 60000 and o["lv"] >= 3]
        l3_pre60 = [o for o in Ll if o["t"] < lt - 60 * 60000 and o["lv"] >= 3]
        l3_inw = [o["t"] for o in Ll if lt - 90 * 60000 <= o["t"] <= lt + 4 * 3600000 and o["lv"] >= 3]
        first = min(l3_inw, default=None)
        live_res[label] = dict(
            pre30_evs=len(cb.merge_l3_events(l3_pre30)),
            pre60_evs=len(cb.merge_l3_events(l3_pre60)),
            first_l3_lead_min=round((lt - first) / 60000.0, 1) if first else None,
            total_l3_pts=sum(1 for o in Ll if o["lv"] >= 3),
        )

    # ── 打印统一汇总表 ──
    base_rep = json.load(open(os.path.join(HERE, "causal_baseline.json"), encoding="utf-8"))
    neg_rep = json.load(open(os.path.join(HERE, "neg_eval_results.json"), encoding="utf-8"))

    print("\n" + "=" * 105)
    print("UNIFIED COMPARISON: 140 POSITIVE WINDOWS (OOF) + 20 NORMAL-DRILLING WELLS + 边31-327 LIVE")
    print("=" * 105)
    hdr = f"{'Model':24s} {'pos_4h%':>7s} {'pos_60m%':>8s} {'pos_30m%':>8s} {'leadMed':>7s} {'neg_FA/d':>9s} {'neg_W/20':>9s} {'neg_L2/d':>9s}"
    print(hdr)
    for mname in ("v4", "v6", "v7_causal_fixed", "v8.3_score_strict(OOF)", "v8.3_score_bal(OOF)"):
        row = neg_rep["models"][mname]
        pr, nr = row["pos"], row["neg"]
        print(f"{mname:24s} {pr['hit3_4h_pct']:6.1f}% {pr['hit3_60m_pct']:7.1f}% {pr['hit3_30m_pct']:7.1f}% "
              f"{str(pr['lead_true_med']):>7s} {nr['neg_fa_ev_per_day']:9.3f} {nr['neg_fa_wells']:4d}/{nr['n_wells']:<4d} {nr['neg_l2_ev_per_day']:9.2f}")

    new_rows = [
        ("v8.4_fixed30_strict", pm_fx_s, nm_fx_s),
        ("v8.4_strict (geom)", pm_84_s, nm_84_s),
        ("v8.4_bal (geom)", pm_84_b, nm_84_b),
        ("v8.4_ops_strict(+ops)", pm_84o_s, nm_84o_s),
        ("v8.4_ops_bal(+ops)", pm_84o_b, nm_84o_b),
    ]
    out_models = {}
    for mname, pm, nm in new_rows:
        pm_s = {k: v for k, v in pm.items() if k != "per_case"}
        nm_s = {k: v for k, v in nm.items() if k != "per_well"}
        out_models[mname] = dict(pos=pm_s, neg=nm_s)
        print(f"{mname:24s} {pm_s['hit3_4h_pct']:6.1f}% {pm_s['hit3_60m_pct']:7.1f}% {pm_s['hit3_30m_pct']:7.1f}% "
              f"{str(pm_s['lead_true_med']):>7s} {nm_s['neg_fa_ev_per_day']:9.3f} {nm_s['neg_fa_wells']:4d}/{nm_s['n_wells']:<4d} {nm_s['neg_l2_ev_per_day']:9.2f}")

    print("\n--- Learned Monotonic Weights (10 features, v8.4_strict) ---")
    for fname, wval in zip(FEAT_NAMES, mdl_84s[0]):
        print(f"  {fname:12s}: {wval:.4f}")
    print(f"  bias={mdl_84s[1]:.4f}, tau_strict={mdl_84s[4]:.3f} (cp={mdl_84s[5]}), tau_bal={mdl_84b[4]:.3f} (cp={mdl_84b[5]})")

    print("\n--- Remaining False Alarms on 20 Negative Wells (OOF) ---")
    for label, ntls in [("v8.4_strict", neg_tls_84s), ("v8.4_ops_strict", neg_tls_84os)]:
        print(f"  [{label}]")
        for i, c in enumerate(neg):
            t0 = c["t0"] + 3600000
            evs = cb.merge_l3_events([o for o in ntls[i] if o["t"] >= t0])
            for e in evs:
                hm = datetime.fromtimestamp(e["a"] / 1000).strftime("%m-%d %H:%M")
                m = int(np.searchsorted(c["t"], e["a"]))
                op = int(c["ops_flag"][min(m, len(c["ops_flag"]) - 1)])
                print(f"    {c['well']:14s} {hm} ({e['n']*5:2d}m) | c15={c['cum15_ex'][min(m,len(c['t'])-1)]:+5.2f} ops={op}")

    print("\n--- Live Case 边31-327 ---")
    for k, v in live_res.items():
        print(f"  {k:18s}: {v}")

    json.dump(dict(
        ablation_geom=ablation_geom,
        models=out_models,
        weights=dict(zip(FEAT_NAMES, [round(float(x), 4) for x in mdl_84s[0]])),
        params=dict(
            strict=dict(b=round(mdl_84s[1], 4), tau=round(mdl_84s[4], 3), cp=mdl_84s[5]),
            bal=dict(b=round(mdl_84b[1], 4), tau=round(mdl_84b[4], 3), cp=mdl_84b[5]),
            ops_strict=dict(b=round(mdl_84os[1], 4), tau=round(mdl_84os[4], 3), cp=mdl_84os[5]),
            ops_bal=dict(b=round(mdl_84ob[1], 4), tau=round(mdl_84ob[4], 3), cp=mdl_84ob[5]),
        ),
        live=live_res,
    ), open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
