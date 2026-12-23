# -*- coding: utf-8 -*-
"""08_eval7.py —— v2/v3/v4/v5/v6 规则复现 + v7 融合规则评估

在 feats7.json（191 窗口、18572 判读点的统一判据原语）上：
  1) 复现 v6.json 中的 6 个既有方案，校验复现口径一致；
  2) 实现融合方案 v7（含 6 项新机制）及其单因素消融版本；
  3) 输出汇总指标与逐窗口结果到 eval7.json。

用法：
  python 08_eval7.py            # 复现校验 + v7 评估
  python 08_eval7.py --search   # 附加参数网格搜索
"""
import os, json, statistics, argparse, itertools

HERE = os.path.dirname(os.path.abspath(__file__))
FEATS = os.path.join(HERE, "feats7.json")
V6J = os.path.join(HERE, "v6.json")
OUT = os.path.join(HERE, "eval7.json")

H_SLOPE, H_CUM = 3.0, 0.5           # 提示级：3σ̂ / 0.5 m³
W_SLOPE, W_CUM = 6.0, 1.0           # 预警级：6σ̂ / 1.0 m³
A_SLOPE, A_CUM = 12.0, 2.0          # 报警级：12σ̂ / 2.0 m³
CONFIRM_HINT = 1.0                  # 累计确认线 m³


# ─────────────────────── 数据装载 ───────────────────────
def load_cases():
    d = json.load(open(FEATS, encoding="utf-8"))
    schema = d["schema"]
    idx = {k: i for i, k in enumerate(schema)}
    cases = []
    for key, c in d["cases"].items():
        rows = c["rows"]
        if not rows:
            cases.append(dict(key=key, well=c["well"], leak_t=c["leak_t"], lt=c["lt"],
                              n_pool=c["n_pool"], vtotal=c["vtotal"],
                              flow_usable=bool(c["flow_usable"]), fp_typ=c["fp_typ"],
                              t0=None, pts=[]))
            continue
        pts = []
        for r in rows:
            pts.append(dict(t=r[idx["t"]], lv_raw=int(r[idx["lv_raw"]]),
                            ks=r[idx["ks"]], k5=r[idx["k5"]], sigma=r[idx["sigma"]],
                            cum=r[idx["cum15"]] or 0.0, dir=r[idx["dir"]],
                            cold=bool(r[idx["cold"]]), dataq=bool(r[idx["dataq"]]),
                            rt_ops=r[idx["rt_ops"]], pstate=r[idx["pstate"]],
                            npool=int(r[idx["npool"]]), transfer=bool(r[idx["transfer"]]),
                            lost=bool(r[idx["lost_return"]]), rate30=r[idx["rate30"]] or 0.0,
                            ev_ext=bool(r[idx["ev_ext"]]), ev_int=bool(r[idx["ev_int"]]),
                            gain=bool(r[idx["gain"]]), flowpc=r[idx["flowpc"]],
                            flow_rel=r[idx["flow_rel"]], spp_rel=r[idx["spp_rel"]],
                            gas=bool(r[idx["gas_rise"]]), persist=int(r[idx["persist"]]),
                            n_inter=int(r[idx["n_inter"]])))
        cases.append(dict(key=key, well=c["well"], leak_t=c["leak_t"], lt=c["lt"],
                          n_pool=c["n_pool"], vtotal=c["vtotal"],
                          flow_usable=bool(c["flow_usable"]), fp_typ=c["fp_typ"],
                          t0=pts[0]["t"] - 3600000, pts=pts))
    return cases


def add_derived(cs):
    """补充派生量：泵稳定标志、15 min 累计同号率与单调性、30 min 漏速档"""
    for c in cs:
        pts = c["pts"]
        for i, f in enumerate(pts):
            ps = [pts[j]["pstate"] for j in range(max(0, i - 2), i + 1)]
            f["pump_stable"] = (len(ps) == 3 and all(p == 1 for p in ps))
            # 同号率（窗口内 15 min 累计同号比例）
            w = [pts[j]["cum"] for j in range(max(0, i - 3), i + 1)]
            if len(w) >= 2:
                pos = sum(1 for v in w if v > 0)
                f["cum_agree"] = max(pos, len(w) - pos) / len(w)
                f["cum_mono"] = all(abs(w[k + 1]) >= abs(w[k]) - 1e-9 for k in range(len(w) - 1))
            else:
                f["cum_agree"], f["cum_mono"] = 1.0, False
            f["slow"] = (f["rate30"] >= 2.5)
            f["slow_strong"] = (f["rate30"] >= 5.0)


# ─────────────────────── v6 口径复现 ───────────────────────
def levels_v6(F, ops_gate=("起下钻",), use_int=False, confirm_min=10,
              lock_off=False, lost_return_fast=False, transfer_l1=True, use_slow=False,
              flow_usable=False):
    out, hot, stop_start, hot_miss = [], {}, None, 0
    for f in F:
        sigma = f["sigma"] or 0.0384
        cum = f["cum"] or 0.0
        cm = abs(cum)
        lv = int(f.get("lv_raw") or 0)
        dirn = f["dir"]
        if f["cold"] or f["dataq"]:
            lv = 0
        inten = bool(lv >= 3 and dirn)
        if inten:
            hot.setdefault(dirn, [f["t"]]); hot_miss = 0
        else:
            hot_miss += 1
            if hot_miss >= 2:
                hot = {}
        hot_ok = bool(dirn and dirn in hot and (f["t"] - hot[dirn][0]) >= confirm_min * 60000)
        if f["pstate"] == 0:
            if stop_start is None:
                stop_start = f["t"]
        else:
            stop_start = None
        why = ""
        if lv >= 3:
            ev_ok = bool(f["ev_ext"]) or (use_int and bool(f["ev_int"]))
            blocks = []
            if f["npool"] < 2:
                blocks.append("干净池不足")
            if f["rt_ops"] in ops_gate:
                blocks.append("作业期")
            if transfer_l1 and f["transfer"]:
                blocks.append("池间转移")
            if not ev_ok:
                blocks.append("无同向旁证")
            if not hot_ok:
                blocks.append("二次确认不足")
            if blocks:
                lv, why = 2, "；".join(blocks)
        r30 = f.get("rate30") or 0.0
        if (use_slow and lv < 2 and r30 >= 2.5 and f["npool"] >= 2
                and f["rt_ops"] not in ops_gate and not f["transfer"] and cm < 1.0):
            lv, dirn, why = 2, "漏", "慢漏"
        if lock_off and f["pstate"] == 0 and not f["lost"] and lv >= 3:
            lv, why = 2, "停泵期（非失返）"
        if transfer_l1 and f["transfer"] and lv >= 2:
            lv, why = 1, "池间一升一降"
        if f["n_inter"] and lv >= 2:
            lv, why = 1, "工况门控"
        out.append(dict(t=f["t"], lv=lv, dir=dirn, cum=cum, why=why,
                        ext=[] if not f["ev_ext"] else ["ev"], intr=[] if not f["ev_int"] else ["iv"],
                        rt_ops=f["rt_ops"], transfer=f["transfer"], lost=f["lost"]))
    if lost_return_fast:
        run = run_un = 0
        for i, o in enumerate(out):
            f = F[i]
            ok = (f["lost"] and flow_usable and f["pstate"] == 1
                  and f["rt_ops"] in ("钻进", "循环") and o["dir"] == "漏" and abs(o["cum"]) >= 0.3)
            ok_un = (f["lost"] and flow_usable and f["pstate"] == 1
                     and o["dir"] == "漏" and abs(o["cum"]) >= 0.3)
            run = run + 1 if (ok and f.get("pump_stable")) else 0
            run_un = run_un + 1 if ok_un else 0
            if run >= 2 and o["lv"] < 3:
                o["lv"] = 3
            elif run_un >= 2 and f["pstate"] == 1 and o["lv"] < 2:
                o["lv"] = 2
    return out


VARIANTS_V6 = {
    "v4":   dict(ops_gate=("起下钻", "循环"), use_int=False, confirm_min=10),
    "v5a":  dict(ops_gate=("起下钻",), use_int=False, confirm_min=10),
    "v5b":  dict(ops_gate=("起下钻",), use_int=True, confirm_min=10),
    "v5c":  dict(ops_gate=("起下钻", "循环"), use_int=False, confirm_min=5),
    "v5":   dict(ops_gate=("起下钻",), use_int=True, confirm_min=5),
    "v6":   dict(ops_gate=("起下钻",), use_int=False, confirm_min=10, lock_off=True,
                 lost_return_fast=True, use_slow=True),
}


# ─────────────────────── v7 融合规则 ───────────────────────
def levels_v7(F, flow_usable=False,
              ops_gate=("起下钻",),          # 融合：只把起下钻当作业态（采 v5），循环期照判
              confirm_min=None,              # None=自适应确认
              ev_mode="event",               # point | event | event+mono
              use_slow=True, slow_l3=False,
              lost_fast=True, lost_as_evidence=True,
              lock_off=True, transfer_l1=True, hysteresis=True,
              event_gap_min=30, ev_cover=0.4,
              min_seg_pts=3, strong_bypass=True,
              gate_soft=True, gate_cum=2.0, transfer_cum_max=2.0,
              allow_int=False, stats=None):
    n = len(F)
    out = []
    hot, hot_miss = {}, 0
    stop_start = None
    prev_l3 = ""

    # ---- 第一遍：点级强度 + 自适应确认 ----
    for i, f in enumerate(F):
        sigma = f["sigma"] or 0.0384
        cum = f["cum"]
        cm = abs(cum)
        lv = int(f["lv_raw"] or 0)
        dirn = f["dir"]
        if f["cold"] or f["dataq"] or f["npool"] < 2:
            lv = 0
        ks = abs(f["ks"] or 0)

        # 自适应确认时长：强信号不等，弱信号多等
        if confirm_min is None:
            if ks >= 24 or cm >= 4.0:
                need = 5
            elif lv >= 3:
                need = 10
            else:
                need = 15
        else:
            need = confirm_min

        inten = bool(lv >= 3 and dirn)
        if inten:
            hot.setdefault(dirn, [f["t"]]); hot_miss = 0
        else:
            hot_miss += 1
            if hot_miss >= 2:
                hot = {}
        hot_ok = bool(dirn and dirn in hot and (f["t"] - hot[dirn][0]) >= need * 60000)

        if f["pstate"] == 0:
            if stop_start is None:
                stop_start = f["t"]
        else:
            stop_start = None

        out.append(dict(t=f["t"], lv=lv, dir=dirn, cum=cum, why="",
                        ext=[], intr=[], rt_ops=f["rt_ops"], ks=f["ks"], k5=f["k5"],
                        sigma=f["sigma"], rate30=f["rate30"], ev_ext=f["ev_ext"],
                        transfer=f["transfer"], lost=f["lost"], hot_ok=hot_ok))

    # ---- 第二遍：事件级旁证聚合（新机制 A + B）----
    seg_ev = [False] * n           # 段内是否具备"段级旁证"
    seg_mono = [False] * n         # 段内是否具备"趋势单调性"替代旁证
    seg_len = [1] * n              # 所在候选段长度（点数）——新机制 G
    i = 0
    while i < n:
        if out[i]["lv"] < 3 or not out[i]["dir"]:
            i += 1
            continue
        j = i
        while (j + 1 < n and out[j + 1]["lv"] >= 3 and out[j + 1]["dir"] == out[i]["dir"]
               and F[j + 1]["t"] - F[j]["t"] <= event_gap_min * 60000):
            j += 1
        idxs = list(range(i, j + 1))
        for k in idxs:
            seg_len[k] = len(idxs)
        if ev_mode in ("event", "event+mono"):
            cover = sum(1 for k in idxs if F[k]["ev_ext"]) / len(idxs)
            mono = (sum(1 for k in idxs if F[k]["cum_agree"] >= 0.8) / len(idxs) >= 0.8
                    and sum(1 for k in idxs if F[k]["cum_mono"]) / len(idxs) >= 0.6
                    and abs(F[j]["cum"]) >= A_CUM)
            ok = (cover >= ev_cover) or (ev_mode == "event+mono" and
                                         (mono or (not flow_usable and cover >= 0.2)))
            for k in idxs:
                seg_ev[k] = ok
                seg_mono[k] = mono
        i = j + 1

    # ---- 第三遍：门控、闸门与分级 ----
    for i, f in enumerate(F):
        o = out[i]
        lv, dirn, why = o["lv"], o["dir"], ""
        if lv >= 1:
            # 干扰门控（新机制 H）：按漏失强度分级，而非一律压到提示级
            if transfer_l1 and f["transfer"] and lv >= 2:
                if gate_soft and abs(f["cum"]) >= transfer_cum_max:
                    lv, why = min(lv, 2), "池间一升一降但净变化较大（降一级）"
                else:
                    lv, why = 1, "池间一升一降（倒罐/配浆）"
            elif f["n_inter"] and lv >= 2:
                if gate_soft and abs(f["cum"]) >= gate_cum:
                    lv, why = min(lv, 2), "工况干扰但漏失量已明确（降一级）"
                else:
                    lv, why = 1, "工况干扰门控"
            if lock_off and f["pstate"] == 0 and not f["lost"] and lv >= 3:
                lv, why = 2, "停泵期（非失返）"
            # 作业态：只降一级
            if f["rt_ops"] in ops_gate and lv >= 3:
                lv, why = 2, "作业期（起下钻）"

        # 失返独立通道（新机制 F）
        if lost_fast and f["lost"] and f["npool"] >= 2 and not f["transfer"] \
                and f["rt_ops"] not in ops_gate:
            if f["pstate"] == 1:
                if f.get("pump_stable") and lv < 3:
                    lv, dirn, why = 3, "漏", "失返（泵稳定）"
                elif lv < 2:
                    lv, dirn, why = 2, "漏", "疑似失返（泵状态变化）"
            if lost_as_evidence:
                f["_lost_ev"] = True

        # 慢漏第三判据（新机制 E）
        if use_slow and f["npool"] >= 2 and not f["transfer"] and f["rt_ops"] not in ops_gate:
            if f["slow"] and lv < 2:
                lv, dirn, why = 2, "漏", "慢漏 %.1f m³/h" % f["rate30"]
            elif slow_l3 and f["slow_strong"] and lv >= 2 and (f["ev_ext"] or o.get("hot_ok")):
                lv, dirn, why = 3, "漏", "强慢漏 %.1f m³/h" % f["rate30"]

        # 三级放行：四要素（外部旁证 / 失返 / 段级旁证 / 单调性替代）
        if lv >= 3:
            blocks = []
            if f["npool"] < 2:
                blocks.append("池数不足")
            if f["rt_ops"] in ops_gate:
                blocks.append("作业期")
            ev_ok = bool(f["ev_ext"]) or (lost_as_evidence and f["lost"]) or (allow_int and bool(f["ev_int"]))
            if ev_mode == "point":
                ev_ok = ev_ok
            else:
                ev_ok = ev_ok or seg_ev[i]
            if not ev_ok:
                blocks.append("无同向旁证")
            if not o["hot_ok"]:
                blocks.append("二次确认不足")
            # 新机制 G：段长与强度联合门槛（孤立 1～2 点毛刺不得升为报警级）
            strong = (abs(f["ks"] or 0) >= 24 or abs(f["cum"]) >= 4.0 or f["lost"])
            g_hit = bool(min_seg_pts and seg_len[i] < min_seg_pts
                         and not (strong_bypass and strong))
            blocks_g = list(blocks)
            if g_hit:
                blocks.append("段长不足（%d 点）" % seg_len[i])
            # 迟滞维持（新机制 D）：已处于同级而强度略降时不立即撤销
            d_hit = False
            if blocks and hysteresis and prev_l3 == f["dir"] and f["dir"] \
                    and (abs(f["ks"] or 0) >= 8 or abs(f["cum"]) >= 1.5) \
                    and ("无同向旁证" not in blocks or ev_ok):
                blocks = []
                d_hit = True
            if stats is not None:
                stats["l3_inten"] = stats.get("l3_inten", 0) + 1
                if g_hit:
                    stats["g_pts"] = stats.get("g_pts", 0) + 1
                    if not blocks_g:                 # G 是唯一致使降级的因素
                        stats["g_decisive"] = stats.get("g_decisive", 0) + 1
                if d_hit:
                    stats["d_pts"] = stats.get("d_pts", 0) + 1
                    if g_hit:
                        stats["d_after_g"] = stats.get("d_after_g", 0) + 1
                if blocks:
                    stats["demoted"] = stats.get("demoted", 0) + 1
            if blocks:
                lv, why = 2, "；".join(blocks)
        if lv >= 3:
            prev_l3 = f["dir"]
        elif not (hysteresis and abs(f["cum"]) >= 1.5):
            prev_l3 = ""
        o["lv"], o["dir"], o["why"] = lv, dirn, why
    return out


# ─────────────────────── 指标 ───────────────────────
def events(L, gap=16 * 60000, min_pts=2):
    ev, cur = [], None
    for o in L:
        if o["lv"] < 2 or (o["dir"] and o["dir"] != "漏"):
            cur = None
            continue
        if cur and o["t"] - cur["b"] <= gap:
            cur["b"] = o["t"]; cur["n"] += 1; cur["l3"] = cur["l3"] or o["lv"] >= 3
        else:
            cur = dict(a=o["t"], b=o["t"], n=1, l3=o["lv"] >= 3)
            ev.append(cur)
    return [e for e in ev if e["n"] >= min_pts]


def case_metrics(c, L, dir_filter=True):
    lt, t0 = c["lt"], c["t0"]
    lo, hi = lt - 30 * 60000, lt + 4 * 3600000
    if dir_filter:
        Ld = L
    else:
        Ld = [dict(o, dir="漏") for o in L]     # 不区分方向（方向不明也算检出）
    ev2 = events(Ld)
    ev3 = [e for e in ev2 if e["l3"]
           ]
    inw2 = [e for e in ev2 if e["b"] >= lo and e["a"] <= hi]
    inw3 = [e for e in ev3 if e["b"] >= lo and e["a"] <= hi]
    pre2 = [e for e in ev2 if e["b"] < lo and e["a"] >= t0 + 3600000]
    pre3 = [e for e in ev3 if e["b"] < lo and e["a"] >= t0 + 3600000]
    # 期外判读点与期外报警点（用于机会水平）
    pre_pts = [o for o in L if (o["t"] < lo or o["t"] > hi) and o["t"] >= t0 + 3600000]
    pre_l3p = sum(1 for o in pre_pts if o["lv"] >= 3)
    pre_l2p = sum(1 for o in pre_pts if o["lv"] == 2)
    hours = max(0.5, (lo - (t0 + 3600000)) / 3600000.0) + \
            max(0.0, (t0 + 43200000 - hi) / 3600000.0)
    first3 = min([e["a"] for e in inw3], default=None)
    first2 = min([e["a"] for e in inw2], default=None)
    first = first3 or first2
    return dict(n_pts=len(L), l2=sum(1 for o in L if o["lv"] == 2),
                l3=sum(1 for o in L if o["lv"] >= 3),
                hit2=bool(inw2), hit3=bool(inw3),
                pre3_ev=len(pre3), pre2_ev=len(pre2),
                pre3_pt=pre_l3p, pre2_pt=pre_l2p, pre_pts=len(pre_pts),
                pre_h=round(hours, 2),
                first=first, first3=first3,
                lead=round((lt - first) / 60000.0, 1) if first else None,
                usable=bool(c["n_pool"] >= 2))


def aggregate(results):
    rs = [r for r in results if r["usable"] and r["n_pts"] > 0]
    n = len(rs)
    hit3 = sum(1 for r in rs if r["hit3"])
    hit2 = sum(1 for r in rs if r["hit2"])
    hit3a = sum(1 for r in rs if r.get("hit3_any"))
    hit2a = sum(1 for r in rs if r.get("hit2_any"))
    pre3_pt = sum(r["pre3_pt"] for r in rs)
    pre3a_pt = sum(r.get("pre3_pt_any", r["pre3_pt"]) for r in rs)
    pre2_ev = sum(r["pre2_ev"] for r in rs)
    pre2a_ev = sum(r.get("pre2_ev_any", r["pre2_ev"]) for r in rs)
    pre_pts = sum(r["pre_pts"] for r in rs)
    pre_h = sum(r["pre_h"] for r in rs)
    leads = [r["lead"] for r in rs if r["hit3"] and r["lead"] is not None]
    return dict(n_win=n, n_all=len(results),
                hit3=hit3, hit2=hit2, hit3a=hit3a, hit2a=hit2a,
                hit3_rate=round(100.0 * hit3 / max(1, n), 1),
                hit2_rate=round(100.0 * hit2 / max(1, n), 1),
                hit3a_rate=round(100.0 * hit3a / max(1, n), 1),
                hit2a_rate=round(100.0 * hit2a / max(1, n), 1),
                pre3_pt=pre3_pt, pre2_ev=pre2_ev,
                pre3_per_h=round(pre3_pt / max(1e-9, pre_h), 3),
                pre2_per_h=round(pre2_ev / max(1e-9, pre_h), 3),
                pre3a_per_h=round(pre3a_pt / max(1e-9, pre_h), 3),
                pre2a_per_h=round(pre2a_ev / max(1e-9, pre_h), 3),
                opp3_pct=round(100.0 * pre3_pt / max(1, pre_pts), 2),
                opp3a_pct=round(100.0 * pre3a_pt / max(1, pre_pts), 2),
                opp2_pct=round(100.0 * (pre3_pt + sum(r["pre2_pt"] for r in rs)) / max(1, pre_pts), 2),
                lead_med=statistics.median(leads) if leads else None,
                lead_min=min(leads) if leads else None,
                lead_max=max(leads) if leads else None,
                n_lead=len(leads),
                lead_early=sum(1 for x in leads if x > 0),
                pre_h=round(pre_h, 1))


def pre2_pt_sum(rs):
    return sum(r["pre2_pt"] for r in rs)


def eval_case(c, L):
    m = case_metrics(c, L, True)
    ma = case_metrics(c, L, False)
    m["hit2_any"] = ma["hit2"]
    m["hit3_any"] = ma["hit3"]
    m["pre2_ev_any"] = ma["pre2_ev"]
    m["pre3_pt_any"] = ma["pre3_pt"]
    return m


def run_all(cases):
    res = {}
    for name, kw in VARIANTS_V6.items():
        rr = []
        for c in cases:
            if not c["pts"]:
                rr.append(dict(key=c["key"], usable=False, n_pts=0, hit3=False, hit2=False,
                               pre3_ev=0, pre2_ev=0, pre3_pt=0, pre2_pt=0, pre_pts=0,
                               pre_h=1.0, l2=0, l3=0, first=None, first3=None, lead=None,
                               hit2_any=False, hit3_any=False, pre2_ev_any=0, pre3_pt_any=0))
                continue
            L = levels_v6(c["pts"], flow_usable=c["flow_usable"], **kw)
            m = eval_case(c, L)
            m["key"] = c["key"]
            rr.append(m)
        res[name] = dict(metrics=aggregate(rr), per_case=rr)
    return res


def run_v7(cases, name, **cfg):
    rr = []
    for c in cases:
        if not c["pts"]:
            rr.append(dict(key=c["key"], usable=False, n_pts=0, hit3=False, hit2=False,
                           pre3_ev=0, pre2_ev=0, pre3_pt=0, pre2_pt=0, pre_pts=0,
                           pre_h=1.0, l2=0, l3=0, first=None, first3=None, lead=None,
                           hit2_any=False, hit3_any=False, pre2_ev_any=0, pre3_pt_any=0))
            continue
        L = levels_v7(c["pts"], flow_usable=c["flow_usable"], **cfg)
        m = eval_case(c, L)
        m["key"] = c["key"]
        rr.append(m)
    return dict(name=name, cfg={k: v for k, v in cfg.items()}, metrics=aggregate(rr), per_case=rr)


V7_BASE = dict(ev_mode="event+mono", use_slow=True, slow_l3=True, lost_fast=True,
               lost_as_evidence=True, lock_off=True, transfer_l1=True, hysteresis=True)

ABLATION = {
    "v7":            dict(V7_BASE),
    "v7-无事件级判决": dict(V7_BASE, ev_mode="point"),
    "v7-无单调性替代": dict(V7_BASE, ev_mode="event"),
    "v7-固定确认10min": dict(V7_BASE, confirm_min=10),
    "v7-无慢漏判据":   dict(V7_BASE, use_slow=False, slow_l3=False),
    "v7-无失返通道":   dict(V7_BASE, lost_fast=False, lost_as_evidence=False),
    "v7-无迟滞":       dict(V7_BASE, hysteresis=False),
    "v7-循环也降级":   dict(V7_BASE, ops_gate=("起下钻", "循环")),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", action="store_true")
    a = ap.parse_args()

    cases = load_cases()
    add_derived(cases)
    print("窗口 %d，判读点 %d" % (len(cases), sum(len(c["pts"]) for c in cases)))

    # 1) 复现校验
    res = run_all(cases)
    if os.path.exists(V6J):
        v6 = json.load(open(V6J, encoding="utf-8"))
        print("\n=== 复现校验（本脚本 vs v6.json）===")
        for name in VARIANTS_V6:
            a3 = sum(v["variants"][name]["l3"] for v in v6.values())
            h3 = sum(1 for v in v6.values() if v["variants"][name]["hit3"])
            b3 = res[name]["metrics"]["l3"] if "l3" in res[name]["metrics"] else None
            b_h3 = res[name]["metrics"]["hit3"]
            print("  %-4s v6.json: L3点=%5d 命中=%3d | 本脚本: 命中=%3d" %
                  (name, a3, h3, b_h3))

    print("\n=== 既有方案汇总（191 窗口，可判读 %d）===" % res["v4"]["metrics"]["n_win"])
    hdr = ("%-8s %8s %8s %8s %10s %10s %8s %8s" %
           ("方案", "hit3漏", "hit2漏", "hit2任向", "期外L3点/h", "期外L2事件/h", "机会L3%", "提前中位"))
    print(hdr)
    for name in VARIANTS_V6:
        M = res[name]["metrics"]
        print("%-8s %7.1f%% %7.1f%% %7.1f%% %10.3f %10.3f %8.2f %8s" %
              (name, M["hit3_rate"], M["hit2_rate"], M["hit2a_rate"],
               M["pre3_per_h"], M["pre2_per_h"], M["opp3_pct"], M["lead_med"]))

    # 2) v7 与消融
    out = dict(reproduce={k: res[k]["metrics"] for k in res}, v7={}, ablation={})
    for name, cfg in ABLATION.items():
        r = run_v7(cases, name, **cfg)
        out["ablation"][name] = dict(cfg=cfg, metrics=r["metrics"], per_case=r["per_case"])

    print("\n=== 融合方案与消融 ===")
    print(hdr)
    rows = sorted(out["ablation"].items(), key=lambda kv: -kv[1]["metrics"]["hit2a_rate"])
    for name, d in rows:
        M = d["metrics"]
        print("%-20s %7.1f%% %7.1f%% %7.1f%% %10.3f %10.3f %8.2f %8s" %
              (name, M["hit3_rate"], M["hit2_rate"], M["hit2a_rate"], M["pre3_per_h"],
               M["pre2_per_h"], M["opp3_pct"], M["lead_med"]))

    # 3) 参数搜索
    if a.search:
        print("\n=== 参数网格搜索（以 命中率-0.5*期外频次 为目标）===")
        best = None
        grid = dict(ev_cover=[0.3, 0.4, 0.5], event_gap_min=[20, 30, 40],
                    confirm_min=[None, 5, 10])
        keys = list(grid)
        for combo in itertools.product(*[grid[k] for k in keys]):
            cfg = dict(V7_BASE); cfg.update(dict(zip(keys, combo)))
            r = run_v7(cases, "grid", **cfg)
            M = r["metrics"]
            score = M["hit2a_rate"] - 40 * M["pre3_per_h"]
            if best is None or score > best[0]:
                best = (score, dict(zip(keys, combo)), M)
        print("最优：", best[1], "→ hit2任向 %.1f%% hit3漏 %.1f%% 期外 %.3f/h 机会 %.2f%%" %
              (best[2]["hit2a_rate"], best[2]["hit3_rate"], best[2]["pre3_per_h"], best[2]["opp3_pct"]))
        out["search_best"] = dict(cfg=best[1], metrics=best[2], score=round(best[0], 2))

    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("\n→ eval7.json")


if __name__ == "__main__":
    main()
