# -*- coding: utf-8 -*-
"""13_holdout.py —— 样本外验证：用"剩余的数据完善窗口"检验 v7，并考察机制 D、G 的触发

样本定义
  入选集  = sel100.json 中选中的 100 个高质量窗口（用于建模/定参）
  样本外  = 其余"有判读点（≥100）且可用池 ≥2"的窗口（数据退化，但不至于不可判）
  说明：样本外的 DATAQ 中位 9.8%、外部旁证覆盖中位 1.5%、其中 9 个窗口返出率通道不可用，
        正好用于检验方法在"数据不理想"时的稳健性，以及机制 D（迟滞）与 G（段长门槛）是否真正起作用。

产物：holdout.json（指标、消融、D/G 触发计数、逐窗口结果）
"""
import os, json, statistics, importlib.util, csv

HERE = os.path.dirname(os.path.abspath(__file__))

spec = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
spec2 = importlib.util.spec_from_file_location("r10", os.path.join(HERE, "10_final7.py"))
r10 = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(r10)
V7 = r10.V7_FINAL
OUT = os.path.join(HERE, "holdout.json")


def run(cases, cfg, want_stats=False):
    """返回 (metrics, per_case, stats_total)"""
    per, tot = [], dict(l3_inten=0, g_pts=0, g_decisive=0, d_pts=0, d_after_g=0, demoted=0)
    for c in cases:
        st = dict() if want_stats else None
        L = ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], stats=st, **cfg) if want_stats \
            else ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], **cfg)
        m = ev.eval_case(c, L)
        m["key"] = c["key"]
        if want_stats and st:
            for k in tot:
                tot[k] += st.get(k, 0)
            m.update({("s_" + k): st.get(k, 0) for k in st})
        # 报—撤反复计数：L3 → L2 → L3（相邻三点）
        flap = 0
        for i in range(len(L) - 2):
            if L[i]["lv"] >= 3 and L[i + 1]["lv"] == 2 and L[i + 2]["lv"] >= 3 \
                    and L[i]["dir"] == L[i + 2]["dir"]:
                flap += 1
        m["flaps"] = flap
        per.append(m)
    return ev.aggregate(per), per, tot


def main():
    sel = json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))
    keys100 = set(sel["keys"])
    allc = [c for c in ev.load_cases() if c["pts"]]
    ev.add_derived(allc)
    c100 = [c for c in allc if c["key"] in keys100]
    rest = [c for c in allc if c["key"] not in keys100]
    hold = [c for c in rest if len(c["pts"]) >= 100 and c["n_pool"] >= 2]
    print("入选 %d | 其余有数据 %d | 样本外 %d" % (len(c100), len(rest), len(hold)))
    q = lambda rs, f: round(statistics.median([f(c) for c in rs]), 4)
    print("样本外质量中位：池 %.0f、停泵 %.0f%%、判读点 %.0f" %
          (q(hold, lambda c: c["n_pool"]),
           100 * q(hold, lambda c: sum(1 for p in c["pts"] if p["pstate"] == 0) / len(c["pts"])),
           q(hold, lambda c: len(c["pts"]))))
    print("样本外：通道不可用 %d 个" % sum(1 for c in hold if not c["flow_usable"]))

    rep = dict(n_select=len(c100), n_holdout=len(hold),
               hold_pts=sum(len(c["pts"]) for c in hold))

    # ── 1. 各版本在样本外的表现 ──
    print("\n=== 1. 样本外（%d 窗口）版本对比 ===" % len(hold))
    rows = []
    for name, kw in (("v4", dict(ops_gate=("起下钻", "循环"), use_int=False, confirm_min=10)),
                     ("v5", dict(ops_gate=("起下钻",), use_int=True, confirm_min=5)),
                     ("v6", dict(ops_gate=("起下钻",), use_int=False, confirm_min=10, lock_off=True,
                                 lost_return_fast=True, use_slow=True))):
        per = []
        for c in hold:
            L = ev.levels_v6(c["pts"], flow_usable=c["flow_usable"], **kw)
            m = ev.eval_case(c, L)
            m["key"] = c["key"]
            per.append(m)
        rows.append(dict(name=name, **{k: v for k, v in ev.aggregate(per).items()}))
    Mh, perh, st = run(hold, V7, want_stats=True)
    rows.append(dict(name="v7", **Mh))
    M100 = run(c100, V7)[0]
    print("%-4s %8s %8s %8s %9s %8s" % ("方案", "hit3漏", "hit2漏", "hit2任向", "期外L3/h", "机会L3%"))
    for r in rows:
        print("%-4s %7.1f%% %7.1f%% %7.1f%% %9.3f %8.2f" %
              (r["name"], r["hit3_rate"], r["hit2_rate"], r["hit2a_rate"],
               r["pre3_per_h"], r["opp3_pct"]))
    print("（对照：入选 100 上 v7 hit3 %.1f%% / hit2任向 %.1f%% / 期外 %.3f）" %
          (M100["hit3_rate"], M100["hit2a_rate"], M100["pre3_per_h"]))
    rep["compare_hold"] = rows
    rep["v7_on_100"] = {k: M100[k] for k in ("hit3_rate", "hit2_rate", "hit2a_rate",
                                             "pre3_per_h", "pre2_per_h", "opp3_pct")}

    # ── 2. 机制 D、G 的触发计数 ──
    print("\n=== 2. 机制 D、G 触发情况 ===")
    print("样本外（v7 全开）：进入报警强度的点数 %d；G 拦截 %d 点（其中唯一致因 %d）；"
          "D 维持 %d 点（其中在 G 之后救回 %d）；最终仍降级 %d 点" %
          (st["l3_inten"], st["g_pts"], st["g_decisive"], st["d_pts"], st["d_after_g"], st["demoted"]))
    M100st = run(c100, V7, want_stats=True)[2]
    print("入选 100（对照）：进入报警强度 %d；G 拦截 %d（唯一致因 %d）；D 维持 %d（G 后救回 %d）" %
          (M100st["l3_inten"], M100st["g_pts"], M100st["g_decisive"],
           M100st["d_pts"], M100st["d_after_g"]))
    rep["trigger"] = dict(holdout=st, select100=M100st)

    # 逐窗口：G/D 触发的窗口数
    win_g = [m["key"] for m in perh if m.get("s_g_pts", 0) > 0]
    win_d = [m["key"] for m in perh if m.get("s_d_pts", 0) > 0]
    print("触发窗口数：G 命中的窗口 %d 个、D 命中的窗口 %d 个（共 %d 窗口）" %
          (len(win_g), len(win_d), len(hold)))
    rep["trigger_windows"] = dict(g=win_g, d=win_d)

    # ── 3. D、G 的消融（样本外）──
    print("\n=== 3. 机制 D/G 消融（样本外）===")
    abl = {}
    for name, cfg in (("v7（D+G 开）", dict(V7)),
                      ("关 D（无迟滞）", dict(V7, hysteresis=False)),
                      ("关 G（无段长门槛）", dict(V7, min_seg_pts=0)),
                      ("G 加严到 3 点", dict(V7, min_seg_pts=3)),
                      ("D+G 全关", dict(V7, hysteresis=False, min_seg_pts=0))):
        M, per_, _ = run(hold, cfg)
        flaps = sum(m["flaps"] for m in per_)
        abl[name] = dict(hit3=M["hit3_rate"], hit2a=M["hit2a_rate"], pre3=M["pre3_per_h"],
                         opp3=M["opp3_pct"], flaps=flaps)
        print("%-18s hit3 %5.1f%% hit2任向 %5.1f%% 期外 %6.3f/h 机会 %5.2f%% 报—撤反复 %d 次" %
              (name, M["hit3_rate"], M["hit2a_rate"], M["pre3_per_h"], M["opp3_pct"], flaps))
    rep["ablation_dg"] = abl

    # ── 4. 100 与样本外合并 = 全量校验 ──
    Mall = run(allc, V7)[0]
    print("\n=== 4. 合并校验（100 + 样本外 + 其余可判读 = 全部 %d 窗口）===" % len(allc))
    print("v7：hit3 %.1f%%、hit2任向 %.1f%%、期外 %.3f/h、机会 %.2f%%" %
          (Mall["hit3_rate"], Mall["hit2a_rate"], Mall["pre3_per_h"], Mall["opp3_pct"]))
    rep["v7_on_all"] = {k: Mall[k] for k in ("n_win", "hit3_rate", "hit2_rate", "hit2a_rate",
                                             "pre3_per_h", "pre2_per_h", "opp3_pct")}

    # ── 5. 逐窗口落盘 ──
    with open(os.path.join(HERE, "per_case_holdout.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["窗口", "判读点", "三级命中", "二级任向命中", "三级点数", "期外三级点",
                    "提前量/min", "G拦截点", "D维持点", "报撤反复"])
        for m in perh:
            w.writerow([m["key"], m["n_pts"], m["hit3"], m.get("hit2_any"), m["l3"],
                        m["pre3_pt"], m["lead"], m.get("s_g_pts", 0), m.get("s_d_pts", 0),
                        m["flaps"]])
    rep["per_case"] = [{k: m[k] for k in ("key", "n_pts", "hit3", "hit2_any", "l3",
                                          "pre3_pt", "lead", "flaps")} for m in perh]
    rep["per_case_stats"] = [{k: m.get(k, 0) for k in ("s_g_pts", "s_d_pts", "s_l3_inten",
                                                       "s_g_decisive", "s_d_after_g")} for m in perh]

    json.dump(rep, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("\n→ holdout.json、per_case_holdout.csv")


if __name__ == "__main__":
    main()
