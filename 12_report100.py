# -*- coding: utf-8 -*-
"""12_report100.py —— 在筛选出的 100 个高质量窗口上重跑全部评估

与 10_final7.py 的评估逻辑完全一致，只是样本换为 sel100.json 选中的 100 个窗口；
单井实况结果直接沿用 report7.json（与窗口筛选无关）。
产物：report100.json、per_case_100.csv
"""
import os, json, statistics, importlib.util, csv, sys

HERE = os.path.dirname(os.path.abspath(__file__))

spec = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

spec2 = importlib.util.spec_from_file_location("r10", os.path.join(HERE, "10_final7.py"))
r10 = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(r10)

V7_FINAL, ABL, SENS = r10.V7_FINAL, r10.ABL, r10.SENS
OUT = os.path.join(HERE, "report100.json")


def metrics_of(cases, cfg):
    return ev.run_v7(cases, "x", **cfg)["metrics"]


def main():
    sel = json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))
    keys = set(sel["keys"])
    cases = [c for c in ev.load_cases() if c["key"] in keys]
    ev.add_derived(cases)
    print("验证样本：%d 个窗口、%d 个判读点" %
          (len(cases), sum(len(c["pts"]) for c in cases)))

    rep = dict(selection=dict(criteria=sel["criteria"], n_total=sel["n_total"],
                              n_pass=sel["n_pass"], n_sel=len(cases),
                              reject=sel["reject_reasons"], compare=sel["compare"]),
               data=dict(n_win=len(cases),
                         n_usable=sum(1 for c in cases if c["n_pool"] >= 2 and c["pts"]),
                         n_pts=sum(len(c["pts"]) for c in cases),
                         n_pool_med=statistics.median([c["n_pool"] for c in cases])))

    # ── 1. 版本对比 ──
    print("\n=== 1. 版本对比（100 窗口）===")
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
    print("%-6s %8s %8s %8s %9s %9s %8s %8s" %
          ("方案", "hit3漏", "hit2漏", "hit2任向", "期外L3/h", "期外L2/h", "机会L3%", "提前中位"))
    for r in cmp_rows:
        print("%-6s %7.1f%% %7.1f%% %7.1f%% %9.3f %9.3f %8.2f %8s" %
              (r["name"], r["hit3_rate"], r["hit2_rate"], r["hit2a_rate"],
               r["pre3_per_h"], r["pre2_per_h"], r["opp3_pct"], r["lead_med"]))

    # ── 2. 消融 ──
    print("\n=== 2. 单因素消融 ===")
    abl = []
    for name, cfg in ABL.items():
        M = metrics_of(cases, cfg)
        abl.append(dict(name=name, hit3=M["hit3_rate"], hit2a=M["hit2a_rate"],
                        pre3=M["pre3_per_h"], opp3=M["opp3_pct"],
                        d_hit3=round(M["hit3_rate"] - M7["hit3_rate"], 1),
                        d_hit2a=round(M["hit2a_rate"] - M7["hit2a_rate"], 1),
                        d_pre3=round(M["pre3_per_h"] - M7["pre3_per_h"], 3)))
        print("%-22s hit3 %5.1f%% (%+5.1f) hit2任向 %5.1f%% (%+5.1f) 期外 %6.3f (%+6.3f)" %
              (name, M["hit3_rate"], abl[-1]["d_hit3"], M["hit2a_rate"], abl[-1]["d_hit2a"],
               M["pre3_per_h"], abl[-1]["d_pre3"]))
    rep["ablation"] = abl

    # ── 3. 敏感性 ──
    print("\n=== 3. 敏感性 ===")
    sens = {}
    for key, vals in SENS.items():
        rows = []
        for v in vals:
            cfg = dict(V7_FINAL); cfg[key] = v
            M = metrics_of(cases, cfg)
            rows.append(dict(v=("自适应" if v is None else v), hit3=M["hit3_rate"],
                             hit2a=M["hit2a_rate"], pre3=M["pre3_per_h"], opp3=M["opp3_pct"]))
        sens[key] = rows
        print("  %-17s %s" % (key, " ".join("%s:%.1f%%/%.3f" % (r["v"], r["hit3"], r["pre3"]) for r in rows)))
    rep["sensitivity"] = sens

    # ── 4. 逐窗口 ──
    rep["per_case"] = [{k: r[k] for k in ("key", "usable", "n_pts", "hit3", "hit2", "hit2_any",
                                          "l3", "l2", "pre3_pt", "pre2_ev", "lead")}
                       for r in r7["per_case"]]
    rep["case_meta"] = [dict(key=c["key"], well=c["well"], leak_t=c["leak_t"],
                             n_pool=c["n_pool"], vtotal=c["vtotal"],
                             flow_usable=c["flow_usable"]) for c in cases]
    with open(os.path.join(HERE, "per_case_100.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["窗口", "判读点", "三级命中", "二级漏向命中", "二级任向命中",
                    "三级点数", "二级点数", "期外三级点", "期外二级事件", "提前量/min"])
        for r in r7["per_case"]:
            w.writerow([r["key"], r["n_pts"], r["hit3"], r["hit2"], r.get("hit2_any"),
                        r["l3"], r["l2"], r["pre3_pt"], r["pre2_ev"], r["lead"]])

    # ── 5. 未命中归因 ──
    miss3 = [r["key"] for r in r7["per_case"] if not r["hit3"]]
    miss2 = [r["key"] for r in r7["per_case"] if not r.get("hit2_any")]
    rep["miss"] = dict(miss3=len(miss3), miss2=len(miss2), keys3=miss3, keys2=miss2)
    print("\n未命中：三级 %d 例、二级及以上(任向) %d 例" % (len(miss3), len(miss2)))

    # ── 6. 单井实况沿用 ──
    try:
        rep["live"] = json.load(open(os.path.join(HERE, "report7.json"), encoding="utf-8"))["live"]
        print("\n单井实况：首个报警级 %s，提前 %s min" % (rep["live"]["first_l3"], rep["live"]["lead_min"]))
    except Exception as e:
        print("单井实况沿用失败：", e)

    json.dump(rep, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("\n→ report100.json、per_case_100.csv")


if __name__ == "__main__":
    main()
