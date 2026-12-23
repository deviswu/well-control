# -*- coding: utf-8 -*-
"""10_final7.py —— 融合方法 v7 的最终评估、消融、敏感性与单井实况验证

产物：
  report7.json        报告用全部指标（版本对比、消融、敏感性、逐窗口、单井实况）
  figs7/*.png/.pdf    报告插图（黑白线条）
"""
import os, sys, json, statistics, importlib.util, csv

HERE = os.path.dirname(os.path.abspath(__file__))
FIGDIR = os.path.join(HERE, "figs7")
os.makedirs(FIGDIR, exist_ok=True)

spec = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

# ── 最终配置（网格搜索：约束 期外报警级 ≤0.10 条/h 下最大化三级漏向命中）──
V7_FINAL = dict(ev.V7_BASE)
V7_FINAL.update(dict(confirm_min=None, ev_cover=0.5, event_gap_min=20,
                     min_seg_pts=2, gate_cum=1.5, transfer_cum_max=1.0))

ABL = {
    "v7（融合方法）":          dict(V7_FINAL),
    "去掉事件级判决":          dict(V7_FINAL, ev_mode="point"),
    "去掉单调性替代旁证":      dict(V7_FINAL, ev_mode="event"),
    "去掉干扰门控软化":        dict(V7_FINAL, gate_soft=False),
    "去掉失返独立通道":        dict(V7_FINAL, lost_fast=False, lost_as_evidence=False),
    "去掉慢漏判据":            dict(V7_FINAL, use_slow=False, slow_l3=False),
    "去掉迟滞维持":            dict(V7_FINAL, hysteresis=False),
    "去掉段长门槛":            dict(V7_FINAL, min_seg_pts=0),
    "去掉自适应确认(固定10min)": dict(V7_FINAL, confirm_min=10),
    "循环期也降级":            dict(V7_FINAL, ops_gate=("起下钻", "循环")),
    "改用池体积派生旁证":      dict(V7_FINAL, allow_int=True),
}

SENS = {
    "confirm_min": [5, 10, 15, None],
    "ev_cover": [0.3, 0.4, 0.5, 0.6, 0.7],
    "gate_cum": [1.0, 1.5, 2.0, 3.0],
    "transfer_cum_max": [0.5, 1.0, 2.0, 3.0],
}


def metrics_of(cases, cfg):
    return ev.run_v7(cases, "x", **cfg)["metrics"]


def main():
    cases = ev.load_cases()
    ev.add_derived(cases)
    tag = "%d 窗口（可判读 %d）" % (len(cases), sum(1 for c in cases if c["n_pool"] >= 2 and c["pts"]))
    print("数据：", tag)

    rep = dict(data=dict(n_win=len(cases),
                         n_usable=sum(1 for c in cases if c["n_pool"] >= 2 and c["pts"]),
                         n_pts=sum(len(c["pts"]) for c in cases)))

    # ── 1. 版本对比 ──
    print("\n=== 1. 版本对比 ===")
    base = ev.run_all(cases)
    cmp_rows = []
    for name in ("v4", "v5a", "v5", "v6"):
        M = base[name]["metrics"]
        cmp_rows.append(dict(name=name, **{k: M[k] for k in
                                           ("hit3_rate", "hit2_rate", "hit2a_rate",
                                            "pre3_per_h", "pre2_per_h", "opp3_pct",
                                            "lead_med", "lead_min", "lead_max", "n_lead", "lead_early")}))
    r7 = ev.run_v7(cases, "v7", **V7_FINAL)
    M7 = r7["metrics"]
    cmp_rows.append(dict(name="v7", **{k: M7[k] for k in
                                       ("hit3_rate", "hit2_rate", "hit2a_rate",
                                        "pre3_per_h", "pre2_per_h", "opp3_pct",
                                        "lead_med", "lead_min", "lead_max", "n_lead", "lead_early")}))
    rep["compare"] = cmp_rows
    print("%-6s %8s %8s %8s %9s %9s %8s" % ("方案", "hit3漏", "hit2漏", "hit2任向", "期外L3/h", "期外L2/h", "机会L3%"))
    for r in cmp_rows:
        print("%-6s %7.1f%% %7.1f%% %7.1f%% %9.3f %9.3f %8.2f" %
              (r["name"], r["hit3_rate"], r["hit2_rate"], r["hit2a_rate"],
               r["pre3_per_h"], r["pre2_per_h"], r["opp3_pct"]))

    # ── 2. 消融 ──
    print("\n=== 2. 单因素消融（每行只改一处）===")
    abl = []
    for name, cfg in ABL.items():
        M = metrics_of(cases, cfg)
        abl.append(dict(name=name,
                        d_hit3=round(M["hit3_rate"] - M7["hit3_rate"], 1),
                        d_hit2a=round(M["hit2a_rate"] - M7["hit2a_rate"], 1),
                        d_pre3=round(M["pre3_per_h"] - M7["pre3_per_h"], 3),
                        hit3=M["hit3_rate"], hit2a=M["hit2a_rate"],
                        pre3=M["pre3_per_h"], opp3=M["opp3_pct"]))
        print("%-22s hit3 %5.1f%% (%+5.1f) hit2任向 %5.1f%% (%+5.1f) 期外 %6.3f (%+6.3f)" %
              (name, M["hit3_rate"], abl[-1]["d_hit3"], M["hit2a_rate"], abl[-1]["d_hit2a"],
               M["pre3_per_h"], abl[-1]["d_pre3"]))
    rep["ablation"] = abl

    # ── 3. 敏感性 ──
    print("\n=== 3. 敏感性（每次只改一项）===")
    sens = {}
    for key, vals in SENS.items():
        rows = []
        for v in vals:
            cfg = dict(V7_FINAL)
            cfg[key] = v
            M = metrics_of(cases, cfg)
            rows.append(dict(v=("自适应" if v is None else v), hit3=M["hit3_rate"],
                             hit2a=M["hit2a_rate"], pre3=M["pre3_per_h"], opp3=M["opp3_pct"]))
            print("  %-17s=%-6s hit3 %5.1f%%  期外 %6.3f/h  机会 %5.2f%%" %
                  (key, ("自适应" if v is None else v), M["hit3_rate"], M["pre3_per_h"], M["opp3_pct"]))
        sens[key] = rows
    rep["sensitivity"] = sens

    # ── 4. 逐窗口结果 ──
    rep["per_case"] = [{k: r[k] for k in ("key", "usable", "n_pts", "hit3", "hit2", "hit2_any",
                                          "l3", "l2", "pre3_pt", "pre2_ev", "lead")}
                       for r in r7["per_case"]]
    keys = [c["key"] for c in cases]
    rep["case_meta"] = [dict(key=c["key"], well=c["well"], leak_t=c["leak_t"],
                             n_pool=c["n_pool"], vtotal=c["vtotal"],
                             flow_usable=c["flow_usable"]) for c in cases]
    with open(os.path.join(HERE, "per_case_v7.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["窗口", "可判读", "判读点", "三级命中", "二级漏向命中", "二级任向命中",
                    "三级点数", "二级点数", "期外三级点", "期外二级事件", "提前量/min"])
        for r in r7["per_case"]:
            w.writerow([r["key"], r["usable"], r["n_pts"], r["hit3"], r["hit2"],
                        r.get("hit2_any"), r["l3"], r["l2"], r["pre3_pt"],
                        r["pre2_ev"], r["lead"]])

    # ── 5. 命中/未命中构成 ──
    usable = [r for r in r7["per_case"] if r["usable"] and r["n_pts"] > 0]
    miss3 = [r["key"] for r in usable if not r["hit3"]]
    miss2 = [r["key"] for r in usable if not r.get("hit2_any")]
    rep["miss"] = dict(miss3=len(miss3), miss2=len(miss2), keys3=miss3, keys2=miss2)
    print("\n未命中：三级 %d 例、二级及以上(任向) %d 例" % (len(miss3), len(miss2)))

    # ── 6. 单井实况验证（边31-327，6 天连续数据）──
    print("\n=== 6. 单井实况验证 ===")
    live = live_case()
    rep["live"] = live
    if live:
        print("  台账时刻 %s | 首个报警级 %s | 提前 %.0f min | 漏前一级以上误判 %d 点 | 全窗 L3 %d 点" %
              (live["leak_t"], live["first_l3"], live["lead_min"], live["pre_l3"], live["n_l3"]))

    json.dump(rep, open(os.path.join(HERE, "report7.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("\n→ report7.json、per_case_v7.csv")
    return rep, r7, cases


def live_case():
    """用同一套原语抽取 + v7 规则，跑边31-327 井 6 天连续数据"""
    import importlib.util as iu
    spec = iu.spec_from_file_location("bf", os.path.join(HERE, "07_build_feats.py"))
    bf = iu.module_from_spec(spec)
    spec.loader.exec_module(bf)
    d = os.path.join(HERE, "case_bian31327")
    w = "边31-327"
    r = "20261020_20261026"
    try:
        c = bf.extract(d, w, r)
    except Exception as e:
        print("  单井提取失败：", e)
        return None
    # 转成 ev 的点结构
    schema = bf.SCHEMA
    idx = {k: i for i, k in enumerate(schema)}
    pts = []
    for row in c["rows"]:
        pts.append(dict(t=row[idx["t"]], lv_raw=int(row[idx["lv_raw"]]), ks=row[idx["ks"]],
                        k5=row[idx["k5"]], sigma=row[idx["sigma"]], cum=row[idx["cum15"]] or 0.0,
                        dir=row[idx["dir"]], cold=bool(row[idx["cold"]]),
                        dataq=bool(row[idx["dataq"]]), rt_ops=row[idx["rt_ops"]],
                        pstate=row[idx["pstate"]], npool=int(row[idx["npool"]]),
                        transfer=bool(row[idx["transfer"]]), lost=bool(row[idx["lost_return"]]),
                        rate30=row[idx["rate30"]] or 0.0, ev_ext=bool(row[idx["ev_ext"]]),
                        ev_int=bool(row[idx["ev_int"]]), gain=bool(row[idx["gain"]]),
                        flowpc=row[idx["flowpc"]], flow_rel=row[idx["flow_rel"]],
                        spp_rel=row[idx["spp_rel"]], gas=bool(row[idx["gas_rise"]]),
                        persist=int(row[idx["persist"]]), n_inter=int(row[idx["n_inter"]])))
    if not pts:
        return None
    c["pts"] = pts
    c["t0"] = pts[0]["t"] - 3600000
    ev.add_derived([c])
    L = ev.levels_v7(pts, flow_usable=bool(c["flow_usable"]), **V7_FINAL)
    lt = c["lt"]
    l3 = [o for o in L if o["lv"] >= 3 and o["dir"] == "漏"]
    first = min([o["t"] for o in l3], default=None)
    pre = [o for o in L if o["lv"] >= 2 and o["t"] < lt - 30 * 60000]
    from datetime import datetime
    fmt = lambda ms: datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M") if ms else None
    return dict(leak_t=c["leak_t"], first_l3=fmt(first),
                leak_ms=lt, first_ms=first, t0_ms=pts[0]["t"] - 3600000,
                lead_min=round((lt - first) / 60000.0, 0) if first else None,
                pre_l3=len([o for o in L if o["lv"] >= 3 and o["t"] < lt - 30 * 60000]),
                pre_l2=len(pre), n_l3=len(l3),
                n_pts=len(L), n_pool=c["n_pool"], vtotal=c["vtotal"],
                t0=fmt(pts[0]["t"]), span_h=round((pts[-1]["t"] - pts[0]["t"]) / 3600000.0, 1),
                series=[dict(t=o["t"], lv=o["lv"], dir=o["dir"], cum=round(o["cum"], 2),
                             ks=o["ks"], why=o["why"]) for o in L])


if __name__ == "__main__":
    main()
