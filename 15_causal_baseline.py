# -*- coding: utf-8 -*-
"""15_causal_baseline.py —— 严格因果、无泄漏基准评估与 v7 缺陷修复对照

修正既有评估与规则中的 4 个评估偏差与 2 个已定位内核 Bug：
  评估口径修正：
    1) 真实三级首报时刻：取窗内首个 lv>=3 且 dir=="漏" 的判读点（不用 L2 事件起点冒充 L3 提前量）
    2) 多时间窗及时检出率：[t-30m, t+30m]、[t-30m, t+60m]、[t-30m, t+4h]，并与旧口径对照
    3) 事件级误报率：漏前背景 [t0+60m, lt-30m] 内独立三级报警事件频次（次/井·天）及点级频次（点/h）
    4) 同长度背景窗实证机会水平（4.5 h 与 1.0 h 窗）+ 严格跨井不重叠划分（hold_strict_wells）
  规则对照：
    - v4, v6, v7_orig（原 08_eval7.py 含未来泄漏与 Bug）
    - v7_causal（仅把 Pass 2 改为严格因果）
    - v7_causal_fixed（Pass 2 严格因果 + 修复 slow_l3 绕过停泵/干扰门控 Bug + 修复 lost_fast 被池体积 hot_ok 拦截 Bug）

输出：causal_baseline.json
"""
import os
import json
import statistics
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))

spec_ev = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec_ev)
spec_ev.loader.exec_module(ev)

spec_r10 = importlib.util.spec_from_file_location("r10", os.path.join(HERE, "10_final7.py"))
r10 = importlib.util.module_from_spec(spec_r10)
spec_r10.loader.exec_module(r10)

V7_CFG = dict(r10.V7_FINAL)


def levels_v7_causal(F, flow_usable=False, fix_bugs=False, **kw):
    """严格因果版 v7：Pass 2 仅使用当前时刻 i 及之前的段内点 [seg_start .. i]。
    fix_bugs=True 时额外修复：
      1) slow_l3 不得绕过 lock_off (pstate==0 且非失返) 与工况干扰 (n_inter>0)；
      2) lost_fast 连续 2 点泵稳定失返独立直通三级，不被池体积 hot_ok 拦回二级。
    """
    cfg = dict(
        ops_gate=("起下钻",),
        confirm_min=None,
        ev_mode="event+mono",
        use_slow=True,
        slow_l3=True,
        lost_fast=True,
        lost_as_evidence=True,
        lock_off=True,
        transfer_l1=True,
        hysteresis=True,
        event_gap_min=20,
        ev_cover=0.5,
        min_seg_pts=2,
        strong_bypass=True,
        gate_soft=True,
        gate_cum=1.5,
        transfer_cum_max=1.0,
        allow_int=False,
    )
    cfg.update(kw)

    n = len(F)
    out = []
    hot, hot_miss = {}, 0
    prev_l3 = ""

    # Pass 1: 点级强度 + 自适应确认（本身因果）
    for f in F:
        cum = f["cum"]
        cm = abs(cum)
        lv = int(f["lv_raw"] or 0)
        dirn = f["dir"]
        if f["cold"] or f["dataq"] or f["npool"] < 2:
            lv = 0
        ks = abs(f["ks"] or 0)
        if cfg["confirm_min"] is None:
            need = 5 if (ks >= 24 or cm >= 4.0) else (10 if lv >= 3 else 15)
        else:
            need = cfg["confirm_min"]
        inten = bool(lv >= 3 and dirn)
        if inten:
            hot.setdefault(dirn, [f["t"]])
            hot_miss = 0
        else:
            hot_miss += 1
            if hot_miss >= 2:
                hot = {}
        hot_ok = bool(dirn and dirn in hot and (f["t"] - hot[dirn][0]) >= need * 60000)
        out.append(dict(
            t=f["t"], lv=lv, dir=dirn, cum=cum, why="",
            rt_ops=f["rt_ops"], ks=f["ks"], k5=f["k5"],
            sigma=f["sigma"], rate30=f["rate30"], ev_ext=f["ev_ext"],
            transfer=f["transfer"], lost=f["lost"], hot_ok=hot_ok,
        ))

    # Pass 2: 严格因果段内旁证聚合（仅看 cur_start .. i）
    seg_ev = [False] * n
    seg_len = [1] * n
    cur_start = None
    for i in range(n):
        if out[i]["lv"] < 3 or not out[i]["dir"]:
            cur_start = None
            continue
        if (cur_start is not None and out[i]["dir"] == out[cur_start]["dir"]
                and F[i]["t"] - F[i - 1]["t"] <= cfg["event_gap_min"] * 60000):
            pass
        else:
            cur_start = i
        idxs = list(range(cur_start, i + 1))
        seg_len[i] = len(idxs)
        if cfg["ev_mode"] in ("event", "event+mono"):
            cover = sum(1 for k in idxs if F[k]["ev_ext"]) / len(idxs)
            mono = (sum(1 for k in idxs if F[k]["cum_agree"] >= 0.8) / len(idxs) >= 0.8
                    and sum(1 for k in idxs if F[k]["cum_mono"]) / len(idxs) >= 0.6
                    and abs(F[i]["cum"]) >= ev.A_CUM)
            seg_ev[i] = (cover >= cfg["ev_cover"]) or (
                cfg["ev_mode"] == "event+mono" and (mono or (not flow_usable and cover >= 0.2))
            )

    # Pass 3: 门控、闸门与分级
    lost_run = 0
    for i, f in enumerate(F):
        o = out[i]
        lv, dirn, why = o["lv"], o["dir"], ""
        if lv >= 1:
            if cfg["transfer_l1"] and f["transfer"] and lv >= 2:
                if cfg["gate_soft"] and abs(f["cum"]) >= cfg["transfer_cum_max"]:
                    lv, why = min(lv, 2), "池间转移降一级"
                else:
                    lv, why = 1, "池间一升一降"
            elif f["n_inter"] and lv >= 2:
                if cfg["gate_soft"] and abs(f["cum"]) >= cfg["gate_cum"]:
                    lv, why = min(lv, 2), "工况干扰降一级"
                else:
                    lv, why = 1, "工况干扰门控"
            if cfg["lock_off"] and f["pstate"] == 0 and not f["lost"] and lv >= 3:
                lv, why = 2, "停泵期（非失返）"
            if f["rt_ops"] in cfg["ops_gate"] and lv >= 3:
                lv, why = 2, "作业期（起下钻）"

        # 失返独立通道
        lost_fast_pass = False
        lost_ok = (cfg["lost_fast"] and f["lost"] and (not fix_bugs or flow_usable)
                   and f["npool"] >= 2 and not f["transfer"] and f["rt_ops"] not in cfg["ops_gate"]
                   and f["pstate"] == 1)
        if lost_ok and f.get("pump_stable"):
            lost_run += 1
            if not fix_bugs:
                if lv < 3:
                    lv, dirn, why = 3, "漏", "失返（泵稳定）"
            elif lost_run >= 2 and (not f["n_inter"] or abs(f["cum"]) >= 0.3):
                lv, dirn, why = 3, "漏", "失返独立通道（泵稳定≥2点）"
                lost_fast_pass = True
        else:
            lost_run = 0
            if lost_ok and lv < 2:
                lv, dirn, why = 2, "漏", "疑似失返（泵状态变化）"

        # 慢漏第三判据
        if cfg["use_slow"] and f["npool"] >= 2 and not f["transfer"] and f["rt_ops"] not in cfg["ops_gate"]:
            gate_blocked = fix_bugs and ((cfg["lock_off"] and f["pstate"] == 0 and not f["lost"]) or f["n_inter"] > 0)
            if f["slow"] and lv < 2 and (not fix_bugs or f["n_inter"] == 0):
                lv, dirn, why = 2, "漏", "慢漏"
            elif (cfg["slow_l3"] and not gate_blocked and f["slow_strong"] and lv >= 2
                  and (f["ev_ext"] or o.get("hot_ok"))):
                lv, dirn, why = 3, "漏", "强慢漏"

        if lv >= 3:
            blocks = []
            if f["npool"] < 2:
                blocks.append("池数不足")
            if f["rt_ops"] in cfg["ops_gate"]:
                blocks.append("作业期")
            ev_ok = (bool(f["ev_ext"]) or (cfg["lost_as_evidence"] and f["lost"])
                     or (cfg["allow_int"] and bool(f["ev_int"])) or (cfg["ev_mode"] != "point" and seg_ev[i]))
            if not ev_ok:
                blocks.append("无同向旁证")
            if not o["hot_ok"] and not lost_fast_pass:
                blocks.append("二次确认不足")
            strong = (abs(f["ks"] or 0) >= 24 or abs(f["cum"]) >= 4.0 or f["lost"])
            if cfg["min_seg_pts"] and seg_len[i] < cfg["min_seg_pts"] and not (cfg["strong_bypass"] and strong) and not lost_fast_pass:
                blocks.append("段长不足")
            if (blocks and cfg["hysteresis"] and prev_l3 == dirn and dirn
                    and (abs(f["ks"] or 0) >= 8 or abs(f["cum"]) >= 1.5) and ev_ok):
                blocks = []
            if blocks:
                lv, why = 2, "；".join(blocks)

        if lv >= 3:
            prev_l3 = dirn
        elif not (cfg["hysteresis"] and abs(f["cum"]) >= 1.5):
            prev_l3 = ""
        o["lv"], o["dir"], o["why"] = lv, dirn, why
    return out


def merge_l3_events(tl, gap_ms=16 * 60000):
    """仅合并 lv>=3 且 dir=='漏' 的真正三级报警点为事件段（不与二级事件混并）。"""
    evs, cur = [], None
    for o in tl:
        if o["lv"] < 3 or o.get("dir") != "漏":
            cur = None
            continue
        if cur and o["t"] - cur["b"] <= gap_ms:
            cur["b"] = o["t"]
            cur["n"] += 1
        else:
            cur = dict(a=o["t"], b=o["t"], n=1)
            evs.append(cur)
    return evs


def eval_strict(cases, tl_fn, step_min=5):
    """严格无偏指标计算，兼容 5 min 与 1 min 序列。"""
    n = len(cases)
    hit3_old = hit3_4h = hit3_60m = hit3_30m = hit3_early = hit2_4h = 0
    leads_true = []
    pre_h_tot = 0.0
    bg_h_tot = 0.0
    pre3_pt_tot = 0
    pre3_ev_tot = 0
    bg3_ev_tot = 0
    pre2_ev_tot = 0
    ch_45_l3 = ch_45_l2 = ch_10_l3 = ch_n = 0
    per_case = []

    for c in cases:
        L = tl_fn(c)
        lt, t0 = c["lt"], c["t0"]
        bg_start = t0 + 3600000
        bg_end = lt - 150 * 60000
        lo = lt - 30 * 60000
        lo_early = lt - 120 * 60000
        hi_30m = lt + 30 * 60000
        hi_60m = lt + 60 * 60000
        hi_4h = lt + 4 * 3600000

        # 旧口径（L2+事件含L3）
        ev2_old = ev.events(L, gap=16 * 60000, min_pts=2)
        ev3_old = [e for e in ev2_old if e["l3"]]
        inw3_old = any(e["b"] >= lo and e["a"] <= hi_4h for e in ev3_old)
        inw2_any = any(e["b"] >= lo and e["a"] <= hi_4h for e in ev.events([dict(o, dir="漏") for o in L]))

        # 真实三级点
        l3_pts_4h = [o["t"] for o in L if o["lv"] >= 3 and o.get("dir") == "漏" and lo <= o["t"] <= hi_4h]
        l3_pts_60m = [t for t in l3_pts_4h if t <= hi_60m]
        l3_pts_30m = [t for t in l3_pts_4h if t <= hi_30m]
        l3_pts_early = [o["t"] for o in L if o["lv"] >= 3 and o.get("dir") == "漏" and lo_early <= o["t"] <= hi_30m]

        if inw3_old:
            hit3_old += 1
        if l3_pts_4h:
            hit3_4h += 1
            leads_true.append(round((lt - min(l3_pts_4h)) / 60000.0, 1))
        if l3_pts_60m:
            hit3_60m += 1
        if l3_pts_30m:
            hit3_30m += 1
        if l3_pts_early:
            hit3_early += 1
        if inw2_any:
            hit2_4h += 1

        # 漏前全段背景误报 [t0+60m, lt-30m)
        pre_pts = [o for o in L if bg_start <= o["t"] < lo]
        l3_evs = merge_l3_events(pre_pts)
        l2_evs = ev.events(pre_pts, gap=16 * 60000, min_pts=2)
        p3_pt = sum(1 for o in pre_pts if o["lv"] >= 3 and o.get("dir") == "漏")
        pre_h = max(0.0, (lo - bg_start) / 3600000.0)
        pre_h_tot += pre_h
        pre3_pt_tot += p3_pt
        pre3_ev_tot += len(l3_evs)
        pre2_ev_tot += len(l2_evs)

        # 纯净远前背景误报 [t0+60m, lt-150m)（排除台账整点/滞后登记造成的提前命中段）
        bg_pts = [o for o in L if bg_start <= o["t"] < bg_end]
        bg_evs = merge_l3_events(bg_pts)
        bg_h = max(0.0, (bg_end - bg_start) / 3600000.0)
        bg_h_tot += bg_h
        bg3_ev_tot += len(bg_evs)

        # 同长度背景窗机会水平
        ch_elig = False
        ch_hit = False
        if bg_start + 4.5 * 3600000 <= lo:
            ch_elig = True
            ch_n += 1
            w45 = [o for o in L if bg_start <= o["t"] <= bg_start + 4.5 * 3600000]
            w10 = [o for o in L if bg_start <= o["t"] <= bg_start + 1.0 * 3600000]
            if any(o["lv"] >= 3 and o.get("dir") == "漏" for o in w45):
                ch_45_l3 += 1
                ch_hit = True
            if ev.events(w45, gap=16 * 60000, min_pts=2):
                ch_45_l2 += 1
            if any(o["lv"] >= 3 and o.get("dir") == "漏" for o in w10):
                ch_10_l3 += 1

        per_case.append(dict(
            key=c["key"], well=c["well"],
            hit3_old=inw3_old, hit3_4h=bool(l3_pts_4h),
            hit3_60m=bool(l3_pts_60m), hit3_30m=bool(l3_pts_30m),
            hit3_early=bool(l3_pts_early),
            lead_true=(round((lt - min(l3_pts_4h)) / 60000.0, 1) if l3_pts_4h else None),
            pre3_ev=len(l3_evs), pre3_pt=p3_pt, pre_h=round(pre_h, 2),
            bg_ev=len(bg_evs), bg_h=round(bg_h, 2),
            ch_45_elig=ch_elig, ch_45_l3=ch_hit,
        ))

    return dict(
        n=n,
        hit3_old_pct=round(100.0 * hit3_old / max(1, n), 1),
        hit3_4h_pct=round(100.0 * hit3_4h / max(1, n), 1),
        hit3_60m_pct=round(100.0 * hit3_60m / max(1, n), 1),
        hit3_30m_pct=round(100.0 * hit3_30m / max(1, n), 1),
        hit3_early_pct=round(100.0 * hit3_early / max(1, n), 1),
        hit2_any_pct=round(100.0 * hit2_4h / max(1, n), 1),
        lead_true_med=round(statistics.median(leads_true), 1) if leads_true else None,
        early_cnt=sum(1 for x in leads_true if x >= 0),
        within_30m_cnt=sum(1 for x in leads_true if x >= -30),
        fa_ev_per_day=round(pre3_ev_tot / max(1e-9, pre_h_tot) * 24.0, 2),
        fa_bg_ev_per_day=round(bg3_ev_tot / max(1e-9, bg_h_tot) * 24.0, 2),
        fa_pt_per_h=round(pre3_pt_tot / max(1e-9, pre_h_tot), 3),
        fa_l2_ev_per_day=round(pre2_ev_tot / max(1e-9, pre_h_tot) * 24.0, 2),
        chance_45h_l3_pct=round(100.0 * ch_45_l3 / max(1, ch_n), 1),
        chance_45h_l2_pct=round(100.0 * ch_45_l2 / max(1, ch_n), 1),
        chance_10h_l3_pct=round(100.0 * ch_10_l3 / max(1, ch_n), 1),
        pre_h_tot=round(pre_h_tot, 1),
        bg_h_tot=round(bg_h_tot, 1),
        pre3_ev_tot=pre3_ev_tot,
        bg3_ev_tot=bg3_ev_tot,
        per_case=per_case,
    )


def main():
    sel_keys = set(json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))["keys"])
    allc = ev.load_cases()
    ev.add_derived(allc)
    usable = [c for c in allc if c["pts"] and c["n_pool"] >= 2]
    c100 = [c for c in usable if c["key"] in sel_keys]
    hold39 = [c for c in usable if c["key"] not in sel_keys and len(c["pts"]) >= 100]
    w100 = set(c["well"] for c in c100)
    hold_strict = [c for c in hold39 if c["well"] not in w100]

    splits = [
        ("usable140", usable),
        ("sel100", c100),
        ("hold39", hold39),
        ("hold_strict_wells", hold_strict),
    ]

    models = {
        "v4": lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v4"]),
        "v6": lambda c: ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **ev.VARIANTS_V6["v6"]),
        "v7_orig": lambda c: ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], **V7_CFG),
        "v7_causal": lambda c: levels_v7_causal(c["pts"], flow_usable=c["flow_usable"], fix_bugs=False, **V7_CFG),
        "v7_causal_fixed": lambda c: levels_v7_causal(c["pts"], flow_usable=c["flow_usable"], fix_bugs=True, **V7_CFG),
    }

    report = {}
    for sname, cs in splits:
        print(f"\n=== {sname} (n={len(cs)}, wells={len(set(c['well'] for c in cs))}) ===")
        hdr = f"{'Model':16s} {'old3%':>6s} {'4h3%':>6s} {'60m3%':>6s} {'30m3%':>6s} {'erly3%':>6s} {'leadMed':>7s} {'FA_ev/d':>8s} {'FA_bg/d':>8s} {'Ch4.5h%':>8s}"
        print(hdr)
        report[sname] = {}
        for mname, fn in models.items():
            res = eval_strict(cs, fn)
            report[sname][mname] = {k: v for k, v in res.items() if k != "per_case"}
            print(f"{mname:16s} {res['hit3_old_pct']:5.1f}% {res['hit3_4h_pct']:5.1f}% {res['hit3_60m_pct']:5.1f}% "
                  f"{res['hit3_30m_pct']:5.1f}% {res['hit3_early_pct']:5.1f}% {str(res['lead_true_med']):>7s} {res['fa_ev_per_day']:8.2f} "
                  f"{res['fa_bg_ev_per_day']:8.2f} {res['chance_45h_l3_pct']:7.1f}%")

    out_path = os.path.join(HERE, "causal_baseline.json")
    json.dump(report, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nSaved -> {out_path}")


if __name__ == "__main__":
    main()
