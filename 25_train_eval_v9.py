# -*- coding: utf-8 -*-
"""25_train_eval_v9.py —— 训练并验证 v9 三工况（泵循环 + 停泵静置 + 起下钻）+ 力学前兆 + 地层/泥浆先验模型

验证体系：
  1) 140 正窗 + 20 纯正常钻进负井：按井号严格 5 折交叉验证（GroupKFold by well，折内严禁未来/同井泄漏）
  2) 增量组分消融：v8.4 基础 -> +力学/地层泥浆先验 -> +Regime 2(停泵静置) -> +Regime 3(起下钻超漏) -> +计划工况门控
  3) 事前风险预警层（提前 15 min ~ 3 h）：量化正样本预警命中率 vs 正常钻进时间覆盖率
  4) 严格时间盲测：仅用 2026-10-20 之前数据冻结模型，在 8 个 2026-10-21 ~ 2026-12-04 新增巡检井漏上与 v4/v6/v7_causal_fixed/v8.3 同口径盲测对比

输出：v9_results.json
"""
import os
import sys
import json
import math
import pickle
import statistics
import collections
import importlib.util
from datetime import datetime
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

spec_neg = importlib.util.spec_from_file_location("neg", os.path.join(HERE, "19_eval_neg_and_calibrate.py"))
neg_mod = importlib.util.module_from_spec(spec_neg)
spec_neg.loader.exec_module(neg_mod)

spec_22 = importlib.util.spec_from_file_location("e22", os.path.join(HERE, "22_eval_v84.py"))
e22 = importlib.util.module_from_spec(spec_22)
spec_22.loader.exec_module(e22)

CACHE_V9 = os.path.join(HERE, "v9_cache.pkl")
CACHE_NEW_V7 = os.path.join(HERE, "v9_new_v7.pkl")
MAT_JSON = os.path.join(HERE, "material_leaks.json")
OUT_PATH = os.path.join(HERE, "v9_results.json")

FEAT_NAMES_V9 = [
    "S_fast", "S_slow", "-k5/sig5", "rate30",
    "-r_flow", "-r_spp", "lost_drop", "joint_flow", "pool_agree",
    "flow_step_up", "rop_surge", "torque_anom", "form_risk", "den_excess",
]

# 候选停泵静置 / 起下钻超漏参数档位（按严格程度从高到低排列，None=关闭该工况）
# 注：c15/r30/ss/pa 已在 15~30 min 窗口上做连续累计与多池一致性确认，故默认 req=1 即可在 20 口正常钻进负井上保持极低/零误报
STATIC_CANDS = [
    None,
    dict(c_stat=4.0, r_stat=6.0, H_stat=3.5, pa_stat=0.50, req=1),
    dict(c_stat=3.0, r_stat=5.0, H_stat=2.8, pa_stat=0.45, req=1),
    dict(c_stat=2.5, r_stat=4.0, H_stat=2.2, pa_stat=0.40, req=1),
    dict(c_stat=2.0, r_stat=3.0, H_stat=1.8, pa_stat=0.35, req=1),
]

TRIP_CANDS = [
    None,
    dict(c_trip=4.0, r_trip=6.0, H_trip=3.5, pa_trip=0.50, req=1),
    dict(c_trip=3.0, r_trip=5.0, H_trip=2.8, pa_trip=0.45, req=1),
    dict(c_trip=2.2, r_trip=3.5, H_trip=2.0, pa_trip=0.35, req=1),
]


def build_formation_prior(material_leaks, exclude_wells=None, cutoff_date="2026-10-21"):
    """严格剔除验证井及未来日期，统计地层风险先验 [0, 1]。"""
    excl = set(exclude_wells or ())
    cnt = collections.Counter()
    for r in material_leaks:
        if r["well"] in excl:
            continue
        if cutoff_date and r.get("t_occ", "")[:10] >= cutoff_date:
            continue
        fm = r.get("formation_norm") or "其他"
        if fm != "其他":
            cnt[fm] += 1
    if not cnt:
        return {}
    mx = max(cnt.values())
    den = math.log1p(mx)
    return {fm: math.log1p(v) / den for fm, v in cnt.items()}


def build_v9_case_pack(c, prior_map):
    """提取 5 min 决策网格上的 14 维 Regime 1 特征 + Regime 2/3 原语 + 事前风险前兆原语。"""
    f_ex = c["f_ex"]
    M = len(c["t"])
    idxs = np.arange(0, M, 5)
    sf = f_ex["sf"][idxs]
    ss = f_ex["ss"][idxs]
    c15 = c["cum15_ex"][idxs]
    c10 = c["cum10_ex"][idxs]
    k5s = -f_ex["k5"][idxs] / np.maximum(0.02, f_ex["sig5"][idxs])
    r30 = c["rate30_ex"][idxs]

    rf_smooth = np.zeros(len(idxs))
    rp_smooth = np.zeros(len(idxs))
    rop_s = np.zeros(len(idxs))
    trq_s = np.zeros(len(idxs))
    fstep_s = np.zeros(len(idxs))
    frisk_s = np.zeros(len(idxs))
    den_s = c["fluid_density"][idxs]

    hz_arr = c["horizon_arr"]
    for k_i, m in enumerate(idxs):
        m0 = max(0, m - 4)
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

        rop_s[k_i] = float(np.max(c["rop_surge"][m0:m + 1]))
        trq_s[k_i] = float(np.max(c["torque_anom"][m0:m + 1]))
        fstep_s[k_i] = float(np.max(c["flow_step_up"][m0:m + 1]))
        frisk_s[k_i] = float(prior_map.get(hz_arr[m], 0.0))

    lost_drop = (c["ev_lost"][idxs] & c["pump_stable"][idxs] & (c10 <= -0.5)).astype(np.float64)
    joint_flow = np.minimum(1.0, ss / 3.0) * rf_smooth
    pa = np.clip(c["pool_agree"][idxs], 0.0, 1.0)
    den_ex = np.clip(den_s - 1.15, 0.0, 1.2)

    X = np.column_stack([
        np.clip(sf, 0.0, 15.0),
        np.clip(ss, 0.0, 20.0),
        np.clip(k5s, 0.0, 30.0),
        np.clip(r30, 0.0, 60.0),
        np.clip(rf_smooth, 0.0, 1.0),
        np.clip(rp_smooth, 0.0, 1.0),
        lost_drop,
        np.clip(joint_flow, 0.0, 1.0),
        pa,
        fstep_s,
        rop_s,
        trq_s,
        frisk_s,
        den_ex,
    ])

    r1_gate = (
        (c["pstate"][idxs] == 1)
        & (~c["transfer"][idxs])
        & (~c["tripping"][idxs])
        & (~c["pump_trans"][idxs])
        & (~c["dataq"][idxs])
        & (c["n_clean"][idxs] >= 2)
        & (c15 <= -0.8)
    )
    r2_gate = (
        (c["pstate"][idxs] == 0)
        & (c["pump_off_dur"][idxs] >= 8)
        & c["bit_still_5m"][idxs]
        & (~c["transfer"][idxs])
        & (~c["dataq"][idxs])
        & (c["n_clean"][idxs] >= 2)
    )
    r3_gate = (
        c["tripping"][idxs]
        & (~c["transfer"][idxs])
        & (~c["dataq"][idxs])
        & (c["n_clean"][idxs] >= 2)
    )

    precursor = (
        ((frisk_s >= 0.4) | (den_s >= 1.45))
        & ((fstep_s > 0.0) | (rop_s >= 1.8) | (trq_s >= 0.4) | (ss >= 1.2))
        & (~c["dataq"][idxs])
        & (~c["transfer"][idxs])
    )

    return dict(
        key=c["key"], well=c["well"], lt=c["lt"], t0=c["t0"],
        ts=c["t"][idxs], X=X, c15=c15, r30=r30, ss=ss, pa=pa,
        ops=c["ops_flag"][idxs],
        r1_gate=r1_gate, r2_gate=r2_gate, r3_gate=r3_gate,
        precursor=precursor,
    )


def decide_v9_from_pack(pack, model, tau_p, confirm_pts=1, static_cfg=None, trip_cfg=None,
                        use_ops_gate=False, use_mech_geo=True):
    w, b, mu, sd = model
    X = pack["X"]
    if not use_mech_geo:
        # 消融：屏蔽后 5 维（仅保留前 9 维传感器+几何基础）
        w_eff = w.copy()
        w_eff[9:] = 0.0
    else:
        w_eff = w
    Xs = (X - mu) / sd
    z = np.clip(Xs @ w_eff + b, -30.0, 30.0)
    prob = 1.0 / (1.0 + np.exp(-z))

    ts = pack["ts"]
    c15 = pack["c15"]
    r30 = pack["r30"]
    ss = pack["ss"]
    pa = pack["pa"]
    ops = pack["ops"]
    r1_gate = pack["r1_gate"]
    r2_gate = pack["r2_gate"]
    r3_gate = pack["r3_gate"]

    out = []
    r1_run = r2_run = r3_run = 0
    for i in range(len(ts)):
        op = int(ops[i]) if use_ops_gate else 0
        hit1 = hit2 = hit3 = False

        if r1_gate[i]:
            if op == 2:
                r1_run = 0
            else:
                tau_eff = min(0.98, tau_p + 0.05) if op == 1 else tau_p
                req = (confirm_pts + 1) if op == 1 else confirm_pts
                r1_run = (r1_run + 1) if prob[i] >= tau_eff else 0
                if r1_run >= req:
                    hit1 = True
        else:
            r1_run = 0

        if static_cfg is not None and r2_gate[i] and op != 2:
            cond2 = (c15[i] <= -static_cfg["c_stat"] and r30[i] >= static_cfg["r_stat"]
                     and ss[i] >= static_cfg["H_stat"] and pa[i] >= static_cfg["pa_stat"])
            r2_run = (r2_run + 1) if cond2 else 0
            if r2_run >= static_cfg.get("req", 1):
                hit2 = True
        else:
            r2_run = 0

        if trip_cfg is not None and r3_gate[i] and op != 2:
            cond3 = (c15[i] <= -trip_cfg["c_trip"] and r30[i] >= trip_cfg["r_trip"]
                     and ss[i] >= trip_cfg["H_trip"] and pa[i] >= trip_cfg["pa_trip"])
            r3_run = (r3_run + 1) if cond3 else 0
            if r3_run >= trip_cfg.get("req", 1):
                hit3 = True
        else:
            r3_run = 0

        if hit1 or hit2 or hit3:
            lv = 3
        elif (r1_gate[i] and prob[i] >= tau_p and op == 2) or ((r1_gate[i] or r2_gate[i] or r3_gate[i]) and c15[i] <= -1.8):
            lv = 2
        else:
            lv = 0
        out.append(dict(t=int(ts[i]), lv=lv, dir=("漏" if lv >= 2 else ""), cum=float(c15[i])))
    return out


def eval_precursor(pos_packs, neg_packs):
    pos_hit = 0
    for p in pos_packs:
        lt = p["lt"]
        m = (p["ts"] >= lt - 3 * 3600000) & (p["ts"] <= lt - 5 * 60000)
        if (p["precursor"] & m).any():
            pos_hit += 1
    neg_pts = 0
    neg_tot = 0
    for p in neg_packs:
        m = p["ts"] >= p["t0"] + 3600000
        neg_tot += int(m.sum())
        neg_pts += int((p["precursor"] & m).sum())
    return dict(
        pos_hit_pct=round(100.0 * pos_hit / max(1, len(pos_packs)), 1),
        neg_time_pct=round(100.0 * neg_pts / max(1, neg_tot), 2),
        lift=round((pos_hit / max(1, len(pos_packs))) / max(1e-6, neg_pts / max(1, neg_tot)), 2),
    )


def main():
    cache = pickle.load(open(CACHE_V9, "rb"))
    pos = cache["pos"]
    neg = cache["neg"]
    future = cache["future"]
    live = cache["live"]
    new_v7 = pickle.load(open(CACHE_NEW_V7, "rb"))
    mat_leaks = json.load(open(MAT_JSON, encoding="utf-8"))

    for c in pos + neg + future + [live]:
        c["f_ex"] = e22.cusum_on_dv(c, "dV_exact")

    folds = neg_mod.build_well_folds(pos, neg, k=5)
    pos_idx = {c["key"]: i for i, c in enumerate(pos)}
    neg_idx = {c["key"]: i for i, c in enumerate(neg)}

    # ── 1. 严格按井号 5 折交叉验证（每次折内重新计算无泄漏地层先验并拟合 Regime 1 + 标定 Regime 2/3）──
    def run_v9_cv(max_neg_fa_d, allow_r2=True, allow_r3=True, use_ops=False, use_mech_geo=True):
        oof_pos_tls = [None] * len(pos)
        oof_neg_tls = [None] * len(neg)
        oof_pos_packs = [None] * len(pos)
        oof_neg_packs = [None] * len(neg)
        fold_models = []
        fold_cfgs = []

        for fwells in folds:
            # 折内严格排除验证井及 2026-10-21 之后未来数据
            prior_f = build_formation_prior(mat_leaks, exclude_wells=fwells, cutoff_date="2026-10-21")
            pos_packs = [build_v9_case_pack(c, prior_f) for c in pos]
            neg_packs = [build_v9_case_pack(c, prior_f) for c in neg]

            tr_pos = [i for i, c in enumerate(pos) if c["well"] not in fwells]
            va_pos = [i for i, c in enumerate(pos) if c["well"] in fwells]
            tr_neg = [i for i, c in enumerate(neg) if c["well"] not in fwells]
            va_neg = [i for i, c in enumerate(neg) if c["well"] in fwells]

            for i in va_pos:
                oof_pos_packs[i] = pos_packs[i]
            for i in va_neg:
                oof_neg_packs[i] = neg_packs[i]

            X_tr_list, y_tr_list = [], []
            for i in tr_pos:
                pk = pos_packs[i]
                lt, ts, c15, gok = pk["lt"], pk["ts"], pk["c15"], pk["r1_gate"]
                m_pos = gok & (ts >= lt - 30 * 60000) & (ts <= lt + 60 * 60000) & (c15 <= -1.0)
                m_bg = gok & (ts >= pk["t0"] + 3600000) & (ts < lt - 150 * 60000)
                if m_pos.any():
                    X_tr_list.append(pk["X"][m_pos]); y_tr_list.append(np.ones(int(m_pos.sum())))
                if m_bg.any():
                    X_tr_list.append(pk["X"][m_bg]); y_tr_list.append(np.zeros(int(m_bg.sum())))
            for i in tr_neg:
                pk = neg_packs[i]
                m_neg = pk["r1_gate"] & (pk["ts"] >= pk["t0"] + 3600000)
                if m_neg.any():
                    X_tr_list.append(pk["X"][m_neg]); y_tr_list.append(np.zeros(int(m_neg.sum())))

            X_tr = np.vstack(X_tr_list)
            y_tr = np.concatenate(y_tr_list)
            mdl = neg_mod.fit_nonneg_logistic(X_tr, y_tr, l2=12.0, n_iter=450, lr=0.15)

            tr_pos_cases = [pos[i] for i in tr_pos]
            tr_neg_cases = [neg[i] for i in tr_neg]

            # Step 1 of fold selection: 先在无 R2/R3 下选最优 Regime 1 (tau_p, cp) 留出 0.05 余量给 R2/R3（或直达上限）
            best_r1 = None
            taus = np.linspace(0.58, 0.94, 15)
            for tau in taus:
                for cp in (1, 2):
                    tl_n = {neg[i]["key"]: decide_v9_from_pack(neg_packs[i], mdl, float(tau), cp, None, None, use_ops, use_mech_geo) for i in tr_neg}
                    nr_tr = neg_mod.eval_neg_set(tr_neg_cases, lambda c: tl_n[c["key"]])
                    if nr_tr["neg_fa_ev_per_day"] <= max_neg_fa_d:
                        tl_p = {pos[i]["key"]: decide_v9_from_pack(pos_packs[i], mdl, float(tau), cp, None, None, use_ops, use_mech_geo) for i in tr_pos}
                        pm_tr = cb.eval_strict(tr_pos_cases, lambda c: tl_p[c["key"]])
                        sc = (pm_tr["hit3_4h_pct"] + 0.5 * pm_tr["hit3_30m_pct"], -nr_tr["neg_fa_ev_per_day"])
                        if best_r1 is None or sc > best_r1[0]:
                            best_r1 = (sc, (float(tau), cp))
            if best_r1 is None:
                best_r1 = ((0.0,), (0.90, 2))
            tau_sel, cp_sel = best_r1[1]

            # Step 2 of fold selection: 若启用 R2/R3，在当前 tau_sel 附近联合微调 (tau_p, static_cfg, trip_cfg)
            s_cands = STATIC_CANDS if allow_r2 else [None]
            t_cands = TRIP_CANDS if allow_r3 else [None]
            tau_cands = sorted(set([tau_sel, min(0.95, tau_sel + 0.03), min(0.96, tau_sel + 0.06)]))
            best_all = None
            for t_c in tau_cands:
                for scfg in s_cands:
                    for tcfg in t_cands:
                        tl_n = {neg[i]["key"]: decide_v9_from_pack(neg_packs[i], mdl, t_c, cp_sel, scfg, tcfg, use_ops, use_mech_geo) for i in tr_neg}
                        nr_tr = neg_mod.eval_neg_set(tr_neg_cases, lambda c: tl_n[c["key"]])
                        if nr_tr["neg_fa_ev_per_day"] <= max_neg_fa_d:
                            tl_p = {pos[i]["key"]: decide_v9_from_pack(pos_packs[i], mdl, t_c, cp_sel, scfg, tcfg, use_ops, use_mech_geo) for i in tr_pos}
                            pm_tr = cb.eval_strict(tr_pos_cases, lambda c: tl_p[c["key"]])
                            sc = (pm_tr["hit3_4h_pct"] + 0.5 * pm_tr["hit3_30m_pct"], -nr_tr["neg_fa_ev_per_day"])
                            if best_all is None or sc > best_all[0]:
                                best_all = (sc, (t_c, cp_sel, scfg, tcfg))
            if best_all is None:
                best_all = ((0.0,), (tau_sel, cp_sel, None, None))

            t_f, cp_f, sc_f, tc_f = best_all[1]
            fold_models.append(mdl)
            fold_cfgs.append((t_f, cp_f, sc_f, tc_f))
            for i in va_pos:
                oof_pos_tls[i] = decide_v9_from_pack(pos_packs[i], mdl, t_f, cp_f, sc_f, tc_f, use_ops, use_mech_geo)
            for i in va_neg:
                oof_neg_tls[i] = decide_v9_from_pack(neg_packs[i], mdl, t_f, cp_f, sc_f, tc_f, use_ops, use_mech_geo)

        pm = cb.eval_strict(pos, lambda c: oof_pos_tls[pos_idx[c["key"]]])
        nm = neg_mod.eval_neg_set(neg, lambda c: oof_neg_tls[neg_idx[c["key"]]])
        pre_stat = eval_precursor(oof_pos_packs, oof_neg_packs)
        return (
            {k: v for k, v in pm.items() if k != "per_case"},
            {k: v for k, v in nm.items() if k != "per_well"},
            pre_stat,
            fold_models,
            fold_cfgs,
        )

    print("运行 5 折按井分组交叉验证与组分消融...", flush=True)
    ablation_rows = []
    configs = [
        ("v9_base_r1_only (v8.4)", 0.15, False, False, False, False),
        ("v9_+mech_geo (R1 only)", 0.15, False, False, False, True),
        ("v9_+R2_static (strict)", 0.15, True, False, False, True),
        ("v9_strict (R1+R2+R3)", 0.15, True, True, False, True),
        ("v9_ops_strict (+ops)", 0.15, True, True, True, True),
        ("v9_balanced (FA<=0.30)", 0.30, True, True, False, True),
        ("v9_ops_bal (+ops,0.30)", 0.30, True, True, True, True),
    ]
    res_map = {}
    pre_overall = None
    for label, fa_cap, r2, r3, ops_f, mg_f in configs:
        pm, nm, pre_s, f_mdls, f_cfgs = run_v9_cv(fa_cap, r2, r3, ops_f, mg_f)
        ablation_rows.append((label, pm, nm))
        res_map[label] = dict(pos=pm, neg=nm, fold_cfgs=f_cfgs)
        if pre_overall is None:
            pre_overall = pre_s
        print(f"  {label:24s} | pos 4h={pm['hit3_4h_pct']:5.1f}% 60m={pm['hit3_60m_pct']:5.1f}% 30m={pm['hit3_30m_pct']:5.1f}% lead={str(pm['lead_true_med']):>5s} "
              f"| neg_FA/d={nm['neg_fa_ev_per_day']:5.3f} ({nm['neg_fa_wells']}/20) neg_L2/d={nm['neg_l2_ev_per_day']:4.2f}", flush=True)

    # ── 2. 冻结 2026-10-20 之前模型并在 8 个 2026-10-21~12-04 新增盲测井漏上验证 ──
    prior_hist = build_formation_prior(mat_leaks, exclude_wells=None, cutoff_date="2026-10-21")
    pos_packs_full = [build_v9_case_pack(c, prior_hist) for c in pos]
    neg_packs_full = [build_v9_case_pack(c, prior_hist) for c in neg]
    fut_packs = [build_v9_case_pack(c, prior_hist) for c in future]
    live_pack = build_v9_case_pack(live, prior_hist)

    X_full, y_full = [], []
    for pk in pos_packs_full:
        lt, ts, c15, gok = pk["lt"], pk["ts"], pk["c15"], pk["r1_gate"]
        m_pos = gok & (ts >= lt - 30 * 60000) & (ts <= lt + 60 * 60000) & (c15 <= -1.0)
        m_bg = gok & (ts >= pk["t0"] + 3600000) & (ts < lt - 150 * 60000)
        if m_pos.any():
            X_full.append(pk["X"][m_pos]); y_full.append(np.ones(int(m_pos.sum())))
        if m_bg.any():
            X_full.append(pk["X"][m_bg]); y_full.append(np.zeros(int(m_bg.sum())))
    for pk in neg_packs_full:
        m_neg = pk["r1_gate"] & (pk["ts"] >= pk["t0"] + 3600000)
        if m_neg.any():
            X_full.append(pk["X"][m_neg]); y_full.append(np.zeros(int(m_neg.sum())))
    mdl_frozen = neg_mod.fit_nonneg_logistic(np.vstack(X_full), np.concatenate(y_full), l2=12.0, n_iter=450, lr=0.15)

    # 从折中选择中位代表超参用于冻结模型盲测
    def pick_rep(label):
        fcs = res_map[label]["fold_cfgs"]
        tau_m = float(statistics.median([x[0] for x in fcs]))
        cp_m = int(statistics.median_low([x[1] for x in fcs]))
        sc_list = [x[2] for x in fcs if x[2] is not None]
        tc_list = [x[3] for x in fcs if x[3] is not None]
        sc_m = sc_list[0] if len(sc_list) >= 3 else None
        tc_m = tc_list[0] if len(tc_list) >= 3 else None
        return tau_m, cp_m, sc_m, tc_m

    tau_s, cp_s, sc_s, tc_s = pick_rep("v9_strict (R1+R2+R3)")
    tau_b, cp_b, sc_b, tc_b = pick_rep("v9_balanced (FA<=0.30)")
    tau_os, cp_os, sc_os, tc_os = pick_rep("v9_ops_strict (+ops)")

    # 8 个未来盲测窗上的基线（v4, v6, v7_causal_fixed）与 v9 对比
    fut_idx = {c["key"]: i for i, c in enumerate(future)}
    v4_fut = cb.eval_strict(new_v7, lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v4"]))
    v6_fut = cb.eval_strict(new_v7, lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v6"]))
    v7_fut = cb.eval_strict(new_v7, lambda c: cb.levels_v7_causal(c["pts"], flow_usable=c["flow_usable"], fix_bugs=True, **cb.V7_CFG))

    v9s_fut = cb.eval_strict(future, lambda c: decide_v9_from_pack(fut_packs[fut_idx[c["key"]]], mdl_frozen, tau_s, cp_s, sc_s, tc_s, False, True))
    v9b_fut = cb.eval_strict(future, lambda c: decide_v9_from_pack(fut_packs[fut_idx[c["key"]]], mdl_frozen, tau_b, cp_b, sc_b, tc_b, False, True))
    v9os_fut = cb.eval_strict(future, lambda c: decide_v9_from_pack(fut_packs[fut_idx[c["key"]]], mdl_frozen, tau_os, cp_os, sc_os, tc_os, True, True))

    # v8.3 冻结模型（同在未来盲测上对比）
    neg_rep = json.load(open(os.path.join(HERE, "neg_eval_results.json"), encoding="utf-8"))
    # 用冻结 v8.3 参数也跑一遍未来 8 窗
    pos_sf83 = [neg_mod.build_score_features(dict(c, f82=c["f_ex"], cum10=c["cum10_ex"], cum15=c["cum15_ex"], rate30=c["rate30_ex"])) for c in pos]
    neg_sf83 = [neg_mod.build_score_features(dict(c, f82=c["f_ex"], cum10=c["cum10_ex"], cum15=c["cum15_ex"], rate30=c["rate30_ex"])) for c in neg]
    fut_sf83 = [neg_mod.build_score_features(dict(c, f82=c["f_ex"], cum10=c["cum10_ex"], cum15=c["cum15_ex"], rate30=c["rate30_ex"])) for c in future]
    X83, y83 = [], []
    for i, c in enumerate(pos):
        X, ts, c15, gok = pos_sf83[i]
        lt = c["lt"]
        mp = gok & (ts >= lt - 30 * 60000) & (ts <= lt + 60 * 60000) & (c15 <= -1.0)
        mb = gok & (ts >= c["t0"] + 3600000) & (ts < lt - 150 * 60000)
        if mp.any(): X83.append(X[mp]); y83.append(np.ones(int(mp.sum())))
        if mb.any(): X83.append(X[mb]); y83.append(np.zeros(int(mb.sum())))
    for i, c in enumerate(neg):
        X, ts, c15, gok = neg_sf83[i]
        mn = gok & (ts >= c["t0"] + 3600000)
        if mn.any(): X83.append(X[mn]); y83.append(np.zeros(int(mn.sum())))
    mdl83 = neg_mod.fit_nonneg_logistic(np.vstack(X83), np.concatenate(y83), l2=10.0, n_iter=450, lr=0.15)
    tau83 = neg_rep["score_info"]["strict"]["tau"]
    v83_fut = cb.eval_strict(future, lambda c: neg_mod.score_to_timeline(*fut_sf83[fut_idx[c["key"]]], mdl83, tau83, 1))

    print("\n" + "=" * 100)
    print(f"STRICT TEMPORAL BLIND TEST ON {len(future)} BRAND-NEW 2026-10-21 ~ 2026-12-04 LEAKS")
    print("=" * 100)
    print(f"{'Model':22s} {'4h3%':>6s} {'60m3%':>6s} {'30m3%':>6s} {'erly3%':>6s} {'leadMed':>7s} {'FA_bg/d':>8s}")
    for mname, r in [
        ("v4", v4_fut), ("v6", v6_fut), ("v7_causal_fixed", v7_fut),
        ("v8.3_strict", v83_fut), ("v9_strict", v9s_fut),
        ("v9_ops_strict", v9os_fut), ("v9_balanced", v9b_fut),
    ]:
        print(f"{mname:22s} {r['hit3_4h_pct']:5.1f}% {r['hit3_60m_pct']:5.1f}% {r['hit3_30m_pct']:5.1f}% "
              f"{r['hit3_early_pct']:5.1f}% {str(r['lead_true_med']):>7s} {r['fa_bg_ev_per_day']:8.2f}")

    print("\n--- Per-Case Breakdown on 8 Brand-New Future Leaks ---")
    for i, c in enumerate(future):
        k = c["key"]
        h_v4 = v4_fut["per_case"][i]["hit3_4h"]
        h_v7 = v7_fut["per_case"][i]["hit3_4h"]
        h_9s = v9s_fut["per_case"][i]["hit3_4h"]
        l_9s = v9s_fut["per_case"][i]["lead_true"]
        h_9b = v9b_fut["per_case"][i]["hit3_4h"]
        l_9b = v9b_fut["per_case"][i]["lead_true"]
        pre_warn = (fut_packs[i]["precursor"] & (fut_packs[i]["ts"] >= c["lt"] - 3 * 3600000) & (fut_packs[i]["ts"] <= c["lt"] - 5 * 60000)).any()
        print(f"  {k:28s} hz={c['horizon_norm']:8s} den={c['fluid_density'][-1]:.2f} | "
              f"v4={int(h_v4)} v7={int(h_v7)} | v9_strict={int(h_9s)}({l_9s}) v9_bal={int(h_9b)}({l_9b}) | preWarn={int(pre_warn)}")

    # 边31-327 连续实况
    live_out = {}
    for lname, (t_, cp_, sc_, tc_, ops_) in [
        ("v9_strict", (tau_s, cp_s, sc_s, tc_s, False)),
        ("v9_ops_strict", (tau_os, cp_os, sc_os, tc_os, True)),
        ("v9_balanced", (tau_b, cp_b, sc_b, tc_b, False)),
    ]:
        Ll = decide_v9_from_pack(live_pack, mdl_frozen, t_, cp_, sc_, tc_, ops_, True)
        lt = live["lt"]
        l3_pre30 = [o for o in Ll if o["t"] < lt - 30 * 60000 and o["lv"] >= 3]
        l3_pre60 = [o for o in Ll if o["t"] < lt - 60 * 60000 and o["lv"] >= 3]
        l3_inw = [o["t"] for o in Ll if lt - 90 * 60000 <= o["t"] <= lt + 4 * 3600000 and o["lv"] >= 3]
        first = min(l3_inw, default=None)
        live_out[lname] = dict(
            pre30_evs=len(cb.merge_l3_events(l3_pre30)),
            pre60_evs=len(cb.merge_l3_events(l3_pre60)),
            first_l3_lead_min=round((lt - first) / 60000.0, 1) if first else None,
            total_l3_pts=sum(1 for o in Ll if o["lv"] >= 3),
        )

    pre_fut = eval_precursor(fut_packs, neg_packs_full)
    print("\n--- Precursor Risk Forecast Layer (15m~3h before leak) ---")
    print(f"  140 Pos OOF vs 20 Neg: pos_hit={pre_overall['pos_hit_pct']}%, neg_time={pre_overall['neg_time_pct']}%, lift={pre_overall['lift']}x")
    print(f"  8 Future Blind vs 20 Neg: fut_hit={pre_fut['pos_hit_pct']}%, neg_time={pre_fut['neg_time_pct']}%, lift={pre_fut['lift']}x")
    print("\n--- Learned Frozen v9 Weights (14 features) ---")
    for fn, wv in zip(FEAT_NAMES_V9, mdl_frozen[0]):
        print(f"  {fn:14s}: {wv:.4f}")
    print(f"  rep_strict=(tau={tau_s:.3f}, cp={cp_s}, R2={sc_s}, R3={tc_s})")
    print(f"  rep_bal   =(tau={tau_b:.3f}, cp={cp_b}, R2={sc_b}, R3={tc_b})")
    print("\n--- Live Case 边31-327 ---")
    for k, v in live_out.items():
        print(f"  {k:16s}: {v}")

    json.dump(dict(
        oof_ablation=[dict(name=a, pos=b, neg=c) for a, b, c in ablation_rows],
        future_blind={m: {k: v for k, v in r.items() if k != "per_case"} for m, r in [
            ("v4", v4_fut), ("v6", v6_fut), ("v7_causal_fixed", v7_fut),
            ("v8.3_strict", v83_fut), ("v9_strict", v9s_fut),
            ("v9_ops_strict", v9os_fut), ("v9_balanced", v9b_fut),
        ]},
        precursor=dict(oof_140=pre_overall, future_8=pre_fut),
        weights=dict(zip(FEAT_NAMES_V9, [round(float(x), 4) for x in mdl_frozen[0]])),
        rep_params=dict(
            strict=dict(tau=round(tau_s, 3), cp=cp_s, r2=sc_s, r3=tc_s),
            balanced=dict(tau=round(tau_b, 3), cp=cp_b, r2=sc_b, r3=tc_b),
            ops_strict=dict(tau=round(tau_os, 3), cp=cp_os, r2=sc_os, r3=tc_os),
        ),
        live=live_out,
    ), open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
