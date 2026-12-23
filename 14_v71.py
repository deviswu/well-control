# -*- coding: utf-8 -*-
"""14_v71.py —— 样本外验证汇总 + 机制 D/G 触发统计 + v7.1（分派式机制 B）

产出：
  v71.json   报告"样本外验证"一节所需的全部数字
  figs7b/fig8_holdout.png|pdf   图 8：分层结果与 v7/v7.1 对比
"""
import os, json, statistics, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "figs7b")
os.makedirs(FIG, exist_ok=True)

spec = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
spec2 = importlib.util.spec_from_file_location("r10", os.path.join(HERE, "10_final7.py"))
r10 = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(r10)
V7 = r10.V7_FINAL
OUT = os.path.join(HERE, "v71.json")


def run(cs, cfgfn, stats=False):
    per, tot, flap = [], {}, 0
    for c in cs:
        st = dict() if stats else None
        cfg = cfgfn(c)
        L = ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], stats=st, **cfg) if stats \
            else ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], **cfg)
        m = ev.eval_case(c, L)
        m["key"] = c["key"]
        per.append(m)
        if st:
            for k, v in st.items():
                tot[k] = tot.get(k, 0) + v
            m.update({("s_" + k): v for k, v in st.items()})
        for i in range(len(L) - 2):
            if L[i]["lv"] >= 3 and L[i + 1]["lv"] == 2 and L[i + 2]["lv"] >= 3 \
                    and L[i]["dir"] == L[i + 2]["dir"]:
                flap += 1
    return ev.aggregate(per), tot, flap, per


def cfg_v7(c):
    return dict(V7)


def cfg_v71(c):
    cfg = dict(V7)
    if not c["flow_usable"]:
        cfg["ev_mode"] = "event"      # 通道不可用 → 关闭机制 B（单调性替代与低覆盖放宽）
    return cfg


def main():
    sel = set(json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))["keys"])
    allc = [c for c in ev.load_cases() if c["pts"]]
    ev.add_derived(allc)
    c100 = [c for c in allc if c["key"] in sel]
    rest = [c for c in allc if c["key"] not in sel]
    hold = [c for c in rest if len(c["pts"]) >= 100 and c["n_pool"] >= 2]
    HB = [c for c in hold if c["flow_usable"]]
    HC = [c for c in hold if not c["flow_usable"]]

    def qual(rs):
        d = [len([p for p in c["pts"] if p["dataq"]]) / len(c["pts"]) for c in rs]
        st = [sum(1 for p in c["pts"] if p["pstate"] == 0) / len(c["pts"]) for c in rs]
        evc = []
        for c in rs:
            n = len(c["pts"])
            evc.append(sum(1 for r in c["pts"] if r["ev_ext"]) / n)
        return dict(n=len(rs), pts=sum(len(c["pts"]) for c in rs),
                    dataq_med=round(100 * statistics.median(d), 1),
                    stop_med=round(100 * statistics.median(st), 1),
                    ev_med=round(100 * statistics.median(evc), 2),
                    flow_bad=sum(1 for c in rs if not c["flow_usable"]),
                    npool_med=statistics.median([c["n_pool"] for c in rs]))

    rep = dict(quality=dict(A=qual(c100), holdout=qual(hold), B=qual(HB), C=qual(HC),
                            n_total=len(allc), n_rest=len(rest)))

    # 各版本在样本外的表现
    ver = {}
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
        ver[name] = ev.aggregate(per)
    ver["v7"] = run(hold, cfg_v7)[0]
    ver["v7.1"] = run(hold, cfg_v71)[0]
    rep["holdout_versions"] = ver

    # 分层（v7 / v7.1）
    strata = {}
    for lab, cs in (("A", c100), ("B", HB), ("C", HC), ("holdout", hold), ("all", allc)):
        m7, st7, flap7, _ = run(cs, cfg_v7, stats=True)
        m71 = run(cs, cfg_v71)[0]
        strata[lab] = dict(v7={k: m7[k] for k in ("n_win", "hit3_rate", "hit2_rate",
                                                  "hit2a_rate", "pre3_per_h", "opp3_pct")},
                           v71={k: m71[k] for k in ("n_win", "hit3_rate", "hit2_rate",
                                                     "hit2a_rate", "pre3_per_h", "opp3_pct")},
                           trigger=st7, flaps=flap7)
    rep["strata"] = strata

    # 触发窗口数
    _, _, _, perh = run(hold, cfg_v7, stats=True)
    rep["trigger_windows"] = dict(
        g=[m["key"] for m in perh if m.get("s_g_pts", 0) > 0],
        d=[m["key"] for m in perh if m.get("s_d_pts", 0) > 0],
        g_dec=[m["key"] for m in perh if m.get("s_g_decisive", 0) > 0])

    # D/G 消融（样本外）
    abl = {}
    for name, cf in (("D+G 开（v7）", lambda c: dict(V7)),
                     ("关 D", lambda c: dict(V7, hysteresis=False)),
                     ("关 G", lambda c: dict(V7, min_seg_pts=0)),
                     ("G 加严到 3 点", lambda c: dict(V7, min_seg_pts=3)),
                     ("D+G 全关", lambda c: dict(V7, hysteresis=False, min_seg_pts=0))):
        M, st, flap, _ = run(hold, cf, stats=True)
        abl[name] = dict(hit3=M["hit3_rate"], hit2a=M["hit2a_rate"], pre3=M["pre3_per_h"],
                         opp3=M["opp3_pct"], flaps=flap,
                         g=st.get("g_pts", 0), g_dec=st.get("g_decisive", 0), d=st.get("d_pts", 0))
    rep["ablation_dg"] = abl

    json.dump(rep, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("→ v71.json")
    for k, v in rep["strata"].items():
        print("%-8s n=%3d v7 hit3 %5.1f/hit2a %5.1f/期外 %6.3f | v7.1 %5.1f/%5.1f/%6.3f | G拦截 %3d(致因 %d) D维持 %d 反复 %d" %
              (k, v["v7"]["n_win"], v["v7"]["hit3_rate"], v["v7"]["hit2a_rate"], v["v7"]["pre3_per_h"],
               v["v71"]["hit3_rate"], v["v71"]["hit2a_rate"], v["v71"]["pre3_per_h"],
               v["trigger"].get("g_pts", 0), v["trigger"].get("g_decisive", 0),
               v["trigger"].get("d_pts", 0), v["flaps"]))
    print("触发窗口：G %d、D %d（共 %d）" %
          (len(rep["trigger_windows"]["g"]), len(rep["trigger_windows"]["d"]), len(hold)))
    make_fig(rep)


def make_fig(rep):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["mathtext.fontset"] = "dejavusans"
    plt.rcParams["font.size"] = 9
    plt.rcParams["axes.linewidth"] = 0.9

    S = rep["strata"]
    labs = ["A 入选 100", "B 样本外" + chr(10) + "通道可用", "C 样本外" + chr(10) + "通道不可用"]
    keys = ["A", "B", "C"]
    fig, axes = plt.subplots(1, 2, figsize=(7.8, 3.4), gridspec_kw=dict(wspace=0.30))

    a = axes[0]
    x = np.arange(len(keys)); w = 0.38
    h3 = [S[k]["v7"]["hit3_rate"] for k in keys]
    h2 = [S[k]["v7"]["hit2a_rate"] for k in keys]
    a.bar(x - w / 2, h2, w, facecolor="white", edgecolor="black", hatch="////", lw=0.9,
          label="二级及以上（任向）")
    a.bar(x + w / 2, h3, w, facecolor="black", edgecolor="black", lw=0.9, label="三级（漏向）")
    for i, (u, v) in enumerate(zip(h2, h3)):
        a.text(i - w / 2, u + 1.5, "%.1f" % u, ha="center", fontsize=7.4)
        a.text(i + w / 2, v + 1.5, "%.1f" % v, ha="center", fontsize=7.4)
    a.set_xticks(x); a.set_xticklabels(labs, fontsize=7.6)
    a.set_ylim(0, 125); a.set_ylabel("命中率 / %", fontsize=8.8)
    a.set_title("(a) v7 的分层命中率", fontsize=9.4)
    a.legend(fontsize=7.2, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 0.995))
    a.grid(axis="y", ls=":", alpha=0.35, lw=0.7)

    b = axes[1]
    p7 = [S[k]["v7"]["pre3_per_h"] for k in keys]
    p71 = [S[k]["v71"]["pre3_per_h"] for k in keys]
    b.bar(x - w / 2, p7, w, facecolor="white", edgecolor="black", hatch="\\\\\\\\", lw=0.9, label="v7")
    b.bar(x + w / 2, p71, w, facecolor="black", edgecolor="black", lw=0.9, label="v7.1（分派式机制 B）")
    for i, (u, v) in enumerate(zip(p7, p71)):
        b.text(i - w / 2, u + 0.006, "%.3f" % u, ha="center", fontsize=7.2)
        b.text(i + w / 2, v + 0.006, "%.3f" % v, ha="center", fontsize=7.2)
    b.axhline(0.10, color="black", ls="--", lw=1.0)
    b.text(2.45, 0.104, "验收线", fontsize=7.2, ha="right")
    b.set_xticks(x); b.set_xticklabels(labs, fontsize=7.6)
    b.set_ylim(0, 0.24)
    b.set_ylabel("期外报警级 /（条·h$^{-1}$）", fontsize=8.8)
    b.set_title("(b) 期外误报：v7 与 v7.1", fontsize=9.4)
    b.legend(fontsize=7.2, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.5, 0.995))
    b.grid(axis="y", ls=":", alpha=0.35, lw=0.7)

    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(FIG, "fig8_holdout." + ext), dpi=300,
                    bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("fig8_holdout ok")


if __name__ == "__main__":
    main()
