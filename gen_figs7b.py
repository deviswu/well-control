# -*- coding: utf-8 -*-
"""gen_figs7.py —— 融合方法验证报告插图（黑白线条，同时输出 PNG 与 PDF）"""
import os, json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from datetime import datetime

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["mathtext.fontset"] = "dejavusans"
plt.rcParams["font.size"] = 9
plt.rcParams["axes.linewidth"] = 0.9
plt.rcParams["axes.edgecolor"] = "black"

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "figs7b")
os.makedirs(FIG, exist_ok=True)
NL = chr(10)
REP = json.load(open(os.path.join(HERE, "report100.json"), encoding="utf-8"))


def save(fig, name):
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(FIG, name + "." + ext), dpi=300, bbox_inches="tight",
                    facecolor="white")
    plt.close(fig)
    print(name, "ok")


# ───────── 图1 v7 总体架构 ─────────
def fig1():
    from matplotlib.patches import FancyBboxPatch
    fig, ax = plt.subplots(figsize=(9.4, 5.3))
    ax.set_xlim(0, 9.4); ax.set_ylim(1.02, 6.35); ax.axis("off")

    def box(x, y, w, h, t, fs=8.2, ls="-", bold=False):
        bs = "round,pad=0.006,rounding_size=0.03" if ls == "-" else "square,pad=0.006"
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=bs, lw=1.0, fc="white",
                                    ec="black", ls=ls, zorder=2))
        ax.text(x + w / 2, y + h / 2, t, ha="center", va="center", fontsize=fs,
                zorder=3, fontweight="bold" if bold else "normal", linespacing=1.4)

    rows = [
        ("第 1 层" + NL + "数据可用性",
         ["1 采集与归一化", "2 井级通道体检", "3 数据质量门控" + NL + "（缺口 / 恢复跳变）"]),
        ("第 2 层" + NL + "量的计算",
         ["4 剔噪池重构", "5 排代补偿" + NL + "（本井在线标定）"]),
        ("第 3 层" + NL + "分级判定",
         ["6 双判据" + NL + "量纲分离", "7 井级" + NL + "噪声标定", "8 五态作业" + NL + "状态机",
          "9 分级" + NL + "与门控", "10 旁证与" + NL + "联动校验", "11 四要素" + NL + "放行"]),
        ("第 4 层" + NL + "事件呈现", ["12 事件化与方向挂钩冷却"]),
    ]
    y = 6.25
    for name, steps in rows:
        h = 0.80 if len(steps) <= 3 else 0.92
        y -= h
        box(0.12, y, 1.24, h, name, fs=8.4, bold=True)
        n = len(steps)
        x0, gap = 1.56, 0.16
        w = (9.26 - x0 - gap * (n - 1)) / n
        for i, st in enumerate(steps):
            box(x0 + i * (w + gap), y, w, h, st, fs=7.8 if n <= 3 else 7.4)
        y -= 0.14

    y_gate = 2.06
    box(0.12, y_gate, 9.14, 0.36,
        "闸门 1：通道不可用 / 数据质量不足 → 只报“不可判”，不输出任何等级", fs=8.2, ls="--")
    box(0.12, y_gate - 0.46, 9.14, 0.36,
        "闸门 2：两判据方向相反 → 最高提示级", fs=8.2, ls="--")
    box(0.12, y_gate - 0.92, 9.14, 0.36,
        "闸门 3：无同向旁证或联动校验不通过 → 不得给出报警级", fs=8.2, ls="--")
    ax.annotate("", xy=(4.7, y_gate + 0.40), xytext=(4.7, 2.28),
                arrowprops=dict(arrowstyle="-|>", color="black", lw=1.0))
    save(fig, "fig1_arch")


# ───────── 图2 版本对比 ─────────
def fig2():
    cmp = {r["name"]: r for r in REP["compare"]}
    order = ["v4", "v5", "v6", "v7"]
    label = {"v4": "v4", "v5": "v5", "v6": "v6", "v7": "v7"}
    fig, axes = plt.subplots(1, 2, figsize=(7.8, 3.4), gridspec_kw=dict(wspace=0.30))
    x = np.arange(len(order))
    w = 0.38
    a = axes[0]
    h3 = [cmp[k]["hit3_rate"] for k in order]
    h2 = [cmp[k]["hit2a_rate"] for k in order]
    a.bar(x - w / 2, h2, w, facecolor="white", edgecolor="black", hatch="////", lw=0.9,
          label="二级及以上命中（任向）")
    a.bar(x + w / 2, h3, w, facecolor="black", edgecolor="black", lw=0.9,
          label="三级命中（漏向）")
    for i, (v2_, v3_) in enumerate(zip(h2, h3)):
        a.text(i - w / 2, v2_ + 1.5, "%.1f" % v2_, ha="center", fontsize=7.6)
        a.text(i + w / 2, v3_ + 1.5, "%.1f" % v3_, ha="center", fontsize=7.6)
    a.set_xticks(x); a.set_xticklabels([label[k] for k in order], fontsize=7.8)
    a.set_ylim(0, 138); a.set_ylabel("命中率 / %", fontsize=9)
    a.set_title("(a) 检出能力", fontsize=9.5, pad=8)
    a.legend(fontsize=7.2, loc="upper center", ncol=2, frameon=False,
             bbox_to_anchor=(0.5, 0.995))
    a.grid(axis="y", ls=":", alpha=0.35, lw=0.7)

    b = axes[1]
    p3 = [cmp[k]["pre3_per_h"] for k in order]
    b.bar(x, p3, 0.5, facecolor="white", edgecolor="black", hatch="\\\\\\\\", lw=0.9)
    for i, v in enumerate(p3):
        b.text(i, v + 0.008, "%.3f" % v, ha="center", fontsize=7.6)
    b.axhline(0.10, color="black", ls="--", lw=1.0)
    b.text(-0.42, 0.108, "验收线 0.10 条/h", fontsize=7.4, ha="left",
           bbox=dict(facecolor="white", edgecolor="none", pad=1.2))
    b.set_xticks(x); b.set_xticklabels([label[k] for k in order], fontsize=7.8)
    b.set_ylabel("事件期外报警级频次 /（条·h$^{-1}$）", fontsize=9)
    b.set_ylim(0, 0.34)
    b.set_title("(b) 误报水平", fontsize=9.5)
    b.grid(axis="y", ls=":", alpha=0.35, lw=0.7)
    save(fig, "fig2_compare")


# ───────── 图3 检出—误报权衡 ─────────
def fig3():
    cmp = {r["name"]: r for r in REP["compare"]}
    try:
        SE = json.load(open(os.path.join(HERE, "search100.json"), encoding="utf-8"))
        grid = SE["all"]
    except Exception:
        grid = []
    fig, axes = plt.subplots(1, 2, figsize=(7.8, 3.6), gridspec_kw=dict(wspace=0.28))
    for ax, key, ylab in ((axes[0], "hit3_rate", "三级命中率（漏向）/ %"),
                          (axes[1], "hit2a_rate", "二级及以上命中率（任向）/ %")):
        if grid:
            gx = [g["pre3"] for g in grid]
            gy = [g[key.replace("_rate", "")] for g in grid]
            ax.scatter(gx, gy, s=4, facecolor="black", edgecolor="black", alpha=0.25, zorder=1,
                       label="参数网格（432 组）")
        mk = {"v4": ("o", "v4"), "v5": ("s", "v5"), "v6": ("^", "v6")}
        off = {"v4": (6, -12), "v5": (-8, -14), "v6": (6, 8)}
        for k, (m_, lab) in mk.items():
            ax.scatter(cmp[k]["pre3_per_h"], cmp[k][key], marker=m_, s=85,
                       facecolor="white", edgecolor="black", lw=1.2, zorder=3)
            ax.annotate(lab, (cmp[k]["pre3_per_h"], cmp[k][key]), xytext=off[k],
                        textcoords="offset points", fontsize=9)
        ax.scatter(cmp["v7"]["pre3_per_h"], cmp["v7"][key], marker="*", s=250,
                   facecolor="black", edgecolor="black", zorder=4)
        ax.annotate("v7（融合）", (cmp["v7"]["pre3_per_h"], cmp["v7"][key]),
                    xytext=(8, -4), textcoords="offset points", fontsize=9, fontweight="bold")
        ax.axvline(0.10, color="black", ls=":", lw=1.0)
        ax.set_xlabel("事件期外报警级频次 /（条·h$^{-1}$）", fontsize=9)
        ax.set_ylabel(ylab, fontsize=9)
        ax.grid(ls=":", alpha=0.35, lw=0.7)
        ax.set_xlim(-0.01, 0.30)
    axes[0].set_ylim(18, 78)
    axes[1].set_ylim(80, 100)
    axes[0].text(0.102, 21, "验收线", fontsize=7.4, rotation=90, va="bottom")
    axes[0].legend(fontsize=7.4, loc="lower right", frameon=False)
    axes[0].set_title("(a) 报警级：命中—误报权衡", fontsize=9.5)
    axes[1].set_title("(b) 预警级及以上：召回接近饱和", fontsize=9.5)
    save(fig, "fig3_tradeoff")


# ───────── 图4 消融 ─────────
def fig4():
    rows = [r for r in REP["ablation"] if not r["name"].startswith("v7（")]
    ren = {"去掉自适应确认(固定10min)": "固定确认 10 min（改为自适应前）",
           "改用池体积派生旁证": "改用池体积派生旁证（v5 做法）",
           "去掉段长门槛": "去掉候选段长门槛",
           "去掉干扰门控软化": "去掉干扰门控软化",
           "去掉事件级判决": "去掉事件级判决",
           "去掉单调性替代旁证": "去掉单调性替代旁证",
           "去掉失返独立通道": "去掉失返独立通道",
           "去掉慢漏判据": "去掉慢漏判据",
           "去掉迟滞维持": "去掉迟滞维持",
           "循环期也降级": "循环期也降级（v4 做法）"}
    rows = sorted(rows, key=lambda r: r["d_hit3"])
    names = [ren.get(r["name"], r["name"]) for r in rows]
    d3 = [r["d_hit3"] for r in rows]
    dp = [r["d_pre3"] for r in rows]

    fig, axes = plt.subplots(2, 1, figsize=(7.4, 6.0), sharey=True,
                             gridspec_kw=dict(hspace=0.30))
    y = np.arange(len(rows))

    a = axes[0]
    a.barh(y, d3, 0.62, facecolor="white", edgecolor="black", hatch="////", lw=0.9)
    for i_, v in enumerate(d3):
        if v >= 0:
            a.text(v + 0.5, i_, "%+.1f" % v, va="center", ha="left", fontsize=7.4)
        else:
            a.text(v - 0.5, i_, "%+.1f" % v, va="center", ha="right", fontsize=7.4)
    a.set_yticks(y); a.set_yticklabels(names, fontsize=7.8)
    a.axvline(0, color="black", lw=0.8)
    a.set_xlim(-17, 24)
    a.set_xlabel("三级漏向命中率变化 / 百分点", fontsize=8.8)
    a.set_title("(a) 各机制对报警级召回的贡献（去掉该机制后的变化）", fontsize=9.5)
    a.grid(axis="x", ls=":", alpha=0.35, lw=0.7)

    b = axes[1]
    b.barh(y, dp, 0.62, facecolor="black", edgecolor="black", lw=0.9)
    for i_, v in enumerate(dp):
        if v >= 0:
            b.text(v + 0.004, i_, "%+.3f" % v, va="center", ha="left", fontsize=7.4)
        else:
            b.text(v - 0.004, i_, "%+.3f" % v, va="center", ha="right", fontsize=7.4)
    b.axvline(0, color="black", lw=0.8)
    b.set_xlim(-0.075, 0.215)
    b.set_xlabel("事件期外报警级频次变化 /（条·h$^{-1}$）", fontsize=8.8)
    b.set_title("(b) 各机制对误报的贡献（正值=更多误报）", fontsize=9.5)
    b.grid(axis="x", ls=":", alpha=0.35, lw=0.7)
    save(fig, "fig4_ablation")


# ───────── 图5 敏感性 ─────────
def fig5():
    S = REP["sensitivity"]
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 3.3), gridspec_kw=dict(wspace=0.34))
    for ax, key, ttl, xt in (
            (axes[0], "confirm_min", "(a) 报警级二次确认时长", "确认时长（“自适应”为本方法取值）"),
            (axes[1], "ev_cover", "(b) 段级旁证覆盖率门槛", "覆盖率门槛")):
        rows = S[key]
        xs = [str(r["v"]) for r in rows]
        h3 = [r["hit3"] for r in rows]
        p3 = [r["pre3"] for r in rows]
        ax.plot(range(len(xs)), h3, "k-o", mfc="white", ms=5, lw=1.1, label="三级命中/%")
        ax.set_xticks(range(len(xs))); ax.set_xticklabels(xs, fontsize=8)
        ax.set_xlabel(xt, fontsize=8.6)
        ax.set_ylabel("三级命中率 / %", fontsize=8.6)
        ax.set_title(ttl, fontsize=9.5)
        ax.grid(ls=":", alpha=0.35, lw=0.7)
        ax2 = ax.twinx()
        ax2.plot(range(len(xs)), p3, "k--^", mfc="white", ms=5, lw=1.0, label="期外频次/(条·h$^{-1}$)")
        ax2.set_ylabel("期外报警级频次 /（条·h$^{-1}$）", fontsize=8.6)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, fontsize=7.4, loc="lower center", frameon=False)
    save(fig, "fig5_sensitivity")


# ───────── 图6 单井实况 ─────────
def fig6():
    live = REP.get("live")
    if not live:
        print("无单井数据"); return
    S = live["series"]
    t = np.array([s["t"] for s in S], float)
    lv = np.array([s["lv"] for s in S])
    cum = np.array([s["cum"] for s in S], float)
    t0 = float(live.get("t0_ms") or t[0])
    hh = (t - t0) / 3600000.0
    leak_h = (float(live["leak_ms"]) - t0) / 3600000.0 if live.get("leak_ms") else None
    first_h = (float(live["first_ms"]) - t0) / 3600000.0 if live.get("first_ms") else None

    fig, axes = plt.subplots(2, 1, figsize=(7.8, 4.8), sharex=True,
                             gridspec_kw=dict(height_ratios=[1.0, 1.5], hspace=0.12))

    # 上图：每小时报警级/预警级判读点计数
    a = axes[0]
    hmax = int(np.ceil(hh.max()))
    bins = np.arange(0, hmax + 1)
    n3, _ = np.histogram(hh[lv >= 3], bins=bins)
    n2, _ = np.histogram(hh[lv == 2], bins=bins)
    a.bar(bins[:-1] + 0.5, n2, 0.85, facecolor="white", edgecolor="black", lw=0.6,
          label="预警级点数")
    a.bar(bins[:-1] + 0.5, n3, 0.85, facecolor="black", edgecolor="black", lw=0.6,
          label="报警级点数")
    a.set_ylabel("每小时判读点数", fontsize=8.8)
    a.legend(fontsize=7.4, loc="upper right", frameon=False, ncol=2)
    a.grid(axis="y", ls=":", alpha=0.3, lw=0.6)

    # 下图：15 min 累计净变化
    b = axes[1]
    b.plot(hh, cum, "k-", lw=0.7)
    b.axhline(0, color="black", lw=0.6)
    for v in (-2.0, 2.0):
        b.axhline(v, color="black", ls="--", lw=0.7)
    b.text(hmax * 0.008, 2.5, "报警线 $\pm$2 m$^3$", fontsize=7.2, ha="left")
    b.set_ylabel("$c_{15}$ / m$^3$", fontsize=8.8)
    b.set_xlabel("时间 / h（自数据起始时刻）", fontsize=8.8)
    b.grid(ls=":", alpha=0.3, lw=0.6)
    b.set_xlim(0, hmax)

    for ax in axes:
        if leak_h is not None:
            ax.axvline(leak_h, color="black", ls="-.", lw=1.0)
        if first_h is not None:
            ax.axvline(first_h, color="black", ls=":", lw=1.0)
    if leak_h is not None:
        axes[0].annotate("台账记录漏失时刻", (leak_h, axes[0].get_ylim()[1] * 0.90),
                         xytext=(6, 0), textcoords="offset points", fontsize=7.4)
    if first_h is not None:
        axes[0].annotate("首个报警级" + NL + "（提前 %.0f min）" % ((leak_h - first_h) * 60),
                         (first_h, axes[0].get_ylim()[1] * 0.70),
                         xytext=(6, 0), textcoords="offset points", fontsize=7.4)
    axes[0].set_title("单井连续运行实况：报警级/预警级点数分布（上）与 15 min 累计净变化（下）",
                      fontsize=9.6)
    save(fig, "fig6_live")


if __name__ == "__main__":
    fig1(); fig2(); fig3(); fig4(); fig5(); fig6()
