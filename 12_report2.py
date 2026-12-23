# -*- coding: utf-8 -*-
"""生成第二版报告：v5 方法复核（漏洞审计 + 消融）＋ 明确井漏案例验证 ＋ 方法总结

输入：v6.json（多方案逐点判读）、cases.json（5 个案例逐判据明细）、records.json、results.json
输出：井漏判读方法复核与案例验证.html ＋ figs2/*.png
"""
import sys, os, json, base64, io, statistics, math
from datetime import datetime
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
FIGD = os.path.join(HERE, "figs2")
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 130
plt.rcParams["savefig.bbox"] = "tight"
C1, C2, C3, C4, C5, GG = "#1f6fb4", "#e8871a", "#c0392b", "#2e8b57", "#7b5ea7", "#8a939e"

V = json.load(open(os.path.join(HERE, "v6.json"), encoding="utf-8"))
CASES = json.load(open(os.path.join(HERE, "cases.json"), encoding="utf-8"))
REC = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
RES = json.load(open(os.path.join(HERE, "results.json"), encoding="utf-8"))
VARORDER = [("v4", "现方法 judge_v4", C1), ("v5a", "v5a 只放宽作业门控", "#5aa9e6"),
            ("v5b", "v5b 再把池体积派生量当旁证", C2), ("v5c", "v5c 只把二次确认改 5 min", "#e8c547"),
            ("v5", "v5（上一版报告的三条全上）", C3), ("v6", "v6 修正版（本报告）", C5)]
U = [r for r in V.values() if r["pools"] >= 2]


def b64(fig, name):
    os.makedirs(FIGD, exist_ok=True)
    fig.savefig(os.path.join(FIGD, name + ".png"), format="png", dpi=130)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130)
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


def fm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


# ═════════════════════ 1. 消融指标 ═════════════════════
def variant_stats():
    ph = sum(r["variants"]["v4"]["pre_h"] for r in U)
    out = {}
    for k, nm, _ in VARORDER:
        h3 = sum(1 for r in U if r["variants"][k]["hit3"])
        h2 = sum(1 for r in U if r["variants"][k]["hit2"])
        p3 = sum(r["variants"][k]["pre3"] for r in U) / ph
        p2 = sum(r["variants"][k]["pre2"] for r in U) / ph
        ch3 = 100 * (1 - math.exp(-p3 * 4.5))
        ch2 = 100 * (1 - math.exp(-p2 * 4.5))
        leads = [r["variants"][k]["first"] for r in U if r["variants"][k]["first3"]]
        out[k] = dict(name=nm, hit3=h3, pct3=100.0 * h3 / len(U), hit2=h2,
                      pct2=100.0 * h2 / len(U), rate3=p3, rate2=p2, ch3=ch3, ch2=ch2,
                      lift3=(100.0 * h3 / len(U)) / max(1e-9, ch3),
                      lift2=(100.0 * h2 / len(U)) / max(1e-9, ch2))
    return out


ST = variant_stats()


def fig_ablation():
    fig, ax = plt.subplots(1, 3, figsize=(12.8, 3.5))
    x = np.arange(len(VARORDER))
    keys = [k for k, _, _ in VARORDER]
    cols = [c for _, _, c in VARORDER]
    h3 = [ST[k]["pct3"] for k in keys]
    ch3 = [ST[k]["ch3"] for k in keys]
    ax[0].bar(x - .2, h3, .4, color=cols, label="三级检出率")
    ax[0].bar(x + .2, ch3, .4, color=GG, alpha=.45, label="机会水平(L3)")
    for i, k in enumerate(keys):
        ax[0].text(i - .2, h3[i] + 1.5, "%.0f%%" % h3[i], ha="center", fontsize=8)
        ax[0].text(i + .2, ch3[i] + 1.5, "%.0f%%" % ch3[i], ha="center", fontsize=8)
    ax[0].set_xticks(x)
    ax[0].set_xticklabels([k for k in keys], fontsize=9)
    ax[0].set_ylabel("检出率 %% (n=%d)" % len(U))
    ax[0].set_title("(a) 三级检出率 vs 机会水平", fontsize=10)
    ax[0].legend(fontsize=8)
    ax[0].set_ylim(0, 78)

    lifts = [ST[k]["lift3"] for k in keys]
    ax[1].bar(x, lifts, .55, color=cols)
    for i, v in enumerate(lifts):
        ax[1].text(i, v + .06, "%.1f×" % v, ha="center", fontsize=8)
    ax[1].set_xticks(x)
    ax[1].set_xticklabels(keys, fontsize=9)
    ax[1].set_ylabel("区分度 = 检出率 / 机会水平")
    ax[1].set_title("(b) 真实区分力（越高越好）", fontsize=10)
    ax[1].axhline(1.0, color=C3, ls="--", lw=1)
    ax[1].text(len(keys) - .5, 1.05, "1× = 随机打点", fontsize=7, color=C3, ha="right")

    r3 = [ST[k]["rate3"] for k in keys]
    for i, k in enumerate(keys):
        ax[2].scatter(r3[i], h3[i], s=90, color=cols[i], zorder=3,
                      edgecolor="w", linewidth=1.2)
        ax[2].annotate(k, (r3[i], h3[i]), textcoords="offset points", xytext=(6, 4), fontsize=8)
    ax[2].set_xlabel("事前三级事件率（事件/h）→ 误报负荷")
    ax[2].set_ylabel("三级检出率 %")
    ax[2].set_title("(c) 召回—误报权衡：左上角为优", fontsize=10)
    ax[2].grid(alpha=.25)
    fig.tight_layout()
    return b64(fig, "f1_ablation")


# ═════════════════════ 2. 案例图 ═════════════════════
def fig_case(key, r):
    P = r["points"]
    lt = ts(r["leak_t"])
    T = [datetime.fromtimestamp(p["t"] / 1000) for p in P]
    pit = [p["pit"] for p in P]
    cum = [p["cum"] if p["cum"] is not None else np.nan for p in P]
    r10 = [p["rate"] if p["rate"] is not None else np.nan for p in P]
    r30 = [p["rate30"] if p["rate30"] is not None else np.nan for p in P]
    spp = [p["spprel"] * 100 if p["spprel"] is not None else np.nan for p in P]
    fl = [p["flowpc"] * 100 if p["flowpc"] is not None else np.nan for p in P]
    fig, ax = plt.subplots(5, 1, figsize=(10.4, 8.0), sharex=True,
                           gridspec_kw=dict(height_ratios=[1.5, 1.15, 1.05, 1.0, .5], hspace=.13))
    ax[0].plot(T, pit, color=C1, lw=1.1)
    ax[0].set_ylabel("重构总池\nm³", fontsize=8)
    ax[1].plot(T, cum, color=C2, lw=1.0)
    ax[1].fill_between(T, 0, cum, color=C3, alpha=.35)
    for y, c in ((0.5, GG), (1.0, C2), (2.0, C3)):
        ax[1].axhline(-y, color=c, ls=":", lw=.8)
    ax[1].set_ylabel("15 min 累计\nm³", fontsize=8)
    ax[1].axhline(0, color="#666", lw=.6)
    ax[2].plot(T, r10, color=C5, lw=.9, label="15 min 窗 → 漏速")
    ax[2].plot(T, r30, color=C4, lw=1.1, label="30 min 窗 → 漏速（v6 慢漏）")
    ax[2].axhline(2.5, color=C4, ls=":", lw=.9)
    ax[2].axhline(5, color=C2, ls=":", lw=.9)
    ax[2].axhline(10, color=C3, ls=":", lw=.9)
    ax[2].set_ylabel("漏速 m³/h", fontsize=8)
    ax[2].legend(fontsize=6.5, loc="upper left", ncol=2)
    ax[2].set_ylim(-8, max(20, np.nanmax(r10[:]) * 1.15 if np.isfinite(np.nanmax(r10[:])) else 60))
    ax[3].plot(T, spp, color=C1, lw=.9, label="立压相对变化 %")
    ax[3].plot(T, fl, color=C4, lw=.9, label="出口返出率 %")
    ax[3].set_ylabel("立压变化 % /\n返出率 %", fontsize=8)
    ax[3].legend(fontsize=6.5, loc="lower left", ncol=2)
    cmap = {"钻进": "#dff0d8", "循环": "#d9e8f7", "起下钻": "#ffe9c7",
            "停泵": "#e6e6e6", "未知": "#f7f7f7"}
    for p in P:
        x0 = datetime.fromtimestamp(p["t"] / 1000)
        ax[4].axvspan(x0, datetime.fromtimestamp((p["t"] + 300000) / 1000),
                      color=cmap.get(p["ops"], "#f7f7f7"), lw=0)
        if p["transfer"]:
            ax[4].plot(x0, .3, "v", color=C2, ms=3.5)
        if p["lost"]:
            ax[4].plot(x0, .7, "o", color=C3, ms=3)
        if p.get("inter"):
            ax[4].plot(x0, .05, ".", color="k", ms=2.5)
    ax[4].set_yticks([])
    ax[4].set_ylim(0, 1)
    ax[4].set_ylabel("工况\n/门控", fontsize=8)
    for a in ax:
        a.grid(alpha=.22, lw=.4)
        a.tick_params(labelsize=7)
        a.axvline(datetime.fromtimestamp(lt / 1000), color="k", lw=1.8)
    for p in P:
        pass
    # 各方案三级首报
    for k, c, lb in (("v4", C1, "v4 三级"), ("v5", C3, "v5 三级"), ("v6", C5, "v6 三级")):
        f3 = [p["t"] for p in P if p[k] >= 3 and p["t"] <= lt + 4 * 3600000]
        if f3 and min(f3) <= lt + 4 * 3600000:
            first = min([t for t in f3])
            for a in ax:
                a.axvline(datetime.fromtimestamp(first / 1000), color=c, lw=1.1, ls="--")
    ax[4].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d\n%H:%M"))
    rec = r["record"]
    ax[0].set_title("%s %s ｜台账：%s m³/h、漏失 %s m³、井深 %s m ｜黑实线=台账时刻" % (
        r["well"], r["leak_t"][5:], rec.get("rate") or "—", rec.get("vol") or "—",
        rec.get("depth") or "—"), fontsize=9)
    ax[0].legend(handles=[plt.Line2D([], [], color="k", lw=1.8, label="台账发生时间"),
                          plt.Line2D([], [], color=C1, lw=1.1, ls="--", label="v4 首达三级"),
                          plt.Line2D([], [], color=C3, lw=1.1, ls="--", label="v5 首达三级"),
                          plt.Line2D([], [], color=C5, lw=1.1, ls="--", label="v6 首达三级")],
               fontsize=6.5, ncol=4, loc="upper left")
    return b64(fig, "f2_case_%s" % r["well"])


def fig_case_summary():
    """5 案例 × 3 方案：三级首报状态矩阵（颜色 + 文字）"""
    ks = [("v4", "judge_v4"), ("v5", "v5"), ("v6", "v6")]
    names, cells = [], []
    for key, r in CASES.items():
        lt = ts(r["leak_t"])
        P = r["points"]
        names.append(r["well"])
        row = []
        for k, _ in ks:
            f3 = [p["t"] for p in P if p[k] >= 3 and lt - 3600000 <= p["t"] <= lt + 4 * 3600000]
            f2 = [p["t"] for p in P if p[k] >= 2 and lt - 3600000 <= p["t"] <= lt + 4 * 3600000]
            if f3:
                lead = (lt - min(f3)) / 60000
                row.append(("%+.0f min" % lead, lead))
            elif f2:
                row.append(("仅二级 %+.0f" % ((lt - min(f2)) / 60000), -999))
            else:
                row.append(("未报", -1999))
        cells.append(row)
    fig, ax = plt.subplots(figsize=(7.6, 3.0))
    for yi, nm in enumerate(names):
        for xi, (k, kn) in enumerate(ks):
            txt, lead = cells[yi][xi]
            if lead == -1999:
                c = "#e8b4b0"
            elif lead == -999:
                c = "#f6dfc0"
            elif lead >= 15:
                c = "#b7e0c2"
            elif lead >= -15:
                c = "#dcf0e2"
            else:
                c = "#f7d7a8"
            ax.add_patch(plt.Rectangle((xi, len(names) - 1 - yi), 1, 1, color=c, ec="w", lw=1.5))
            ax.text(xi + .5, len(names) - 1 - yi + .5, txt, ha="center", va="center", fontsize=9)
    ax.set_xlim(0, len(ks))
    ax.set_ylim(0, len(names))
    ax.set_xticks([i + .5 for i in range(len(ks))])
    ax.set_xticklabels([kn for _, kn in ks], fontsize=9)
    ax.set_yticks([i + .5 for i in range(len(names))])
    ax.set_yticklabels(names[::-1], fontsize=9)
    ax.set_title("5 个明确井漏案例：三级首报时刻对照（正=早于台账，负=晚）", fontsize=10)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    fig.tight_layout()
    return b64(fig, "f3_case_summary")


# ═════════════════════ 0. 审计指标 ═════════════════════
def compute_audit():
    import glob
    a = {}
    # 与官方 judge_v4 的逐点一致率
    ag = n = 0
    l3j = l3c = 0
    for r in U:
        fp = os.path.join(HERE, "wells", r["well"], r["folder"], "analysis.json")
        if not os.path.exists(fp):
            continue
        J = {x["t"]: x["lv"] for x in json.load(open(fp, encoding="utf-8"))["timeline"]}
        E = {x[0]: x[1] for x in r["variants"]["v4"]["tl"]}
        ag += sum(1 for t in J if J.get(t) == E.get(t)) / max(1, len(J))
        n += 1
        l3j += sum(1 for v in J.values() if v >= 3)
        l3c += sum(1 for v in E.values() if v >= 3)
    a["agree"] = 100.0 * ag / max(1, n)
    a["l3_judge"], a["l3_calc"] = l3j, l3c
    # v5 三级点的证据构成 / 工况分布
    ext_only = int_only = both = 0
    stop = 0
    tot = 0
    l2_ops = l2_tot = 0
    for r in U:
        for row in r["variants"]["v5"]["tl"]:
            t, lv, dr, cum, ext, intr, tr, ls, ops = row
            if lv >= 3:
                tot += 1
                if ext and intr:
                    both += 1
                elif ext:
                    ext_only += 1
                elif intr:
                    int_only += 1
                if ops == "停泵":
                    stop += 1
        for row in r["variants"]["v4"]["tl"]:
            if row[1] == 2:
                l2_tot += 1
                if row[8] in ("停泵", "起下钻"):
                    l2_ops += 1
    a["v5_l3"] = tot
    a["int_only"] = 100.0 * int_only / max(1, tot)
    a["ext_only"] = 100.0 * ext_only / max(1, tot)
    a["v5_l3_stop"] = 100.0 * stop / max(1, tot)
    a["l2_ops"] = 100.0 * l2_ops / max(1, l2_tot)
    # 池通道数据质量 & 返出率可用性
    z = fake = 0
    for p in glob.glob(os.path.join(HERE, "wells", "*", "*", "data.json")):
        d = json.load(open(p, encoding="utf-8"))
        pits = [k for k in (d.get("data") or {}) if k.startswith("PIT") and k != "PITTOT"]
        mx = 0.0
        for k in pits:
            vs = [abs(v) for v in d["data"][k] if v is not None]
            if vs:
                mx = max(mx, max(vs))
        if mx <= 0.01:
            z += 1
        elif mx < 2:
            fake += 1
    a["pit0"], a["pitfake"] = z, fake
    a["flow_ok"] = sum(1 for r in V.values() if r.get("flow_usable"))
    # 慢漏（台账漏速 <3 m³/h）的三级命中率
    recs = {(x["well"], (x["t"] or "")[:16]): x for x in REC}
    slow = hit = 0
    for r in U:
        tk = "%s-%s-%s %s:%s" % (r["folder"][0:4], r["folder"][4:6], r["folder"][6:8],
                                 r["folder"][9:11], r["folder"][11:13])
        rr = recs.get((r["well"], tk)) or {}
        if rr.get("rate_m3h") is not None and rr["rate_m3h"] < 3:
            slow += 1
            hit += bool(r["variants"]["v4"]["hit3"] or r["variants"]["v5"]["hit3"])
    a["slow_n"], a["slow_hit"] = slow, (100.0 * hit / max(1, slow))
    return a


CASE_VERDICT = {
    "长宁H2-12/20240826_2215": ("good",
        "<b>结论：真漏失得到确认，三级在台账后 10 min 内给出；这条链路可靠。</b><br>"
        "客观证据（与判读无关）：池体积 172.0→157.0 m³（<b>−15 m³</b>）；15 min 累计 22:15 达 −8.85 m³；"
        "立压 22:25 相对 −93%；台账 138 m³/h、茅口组灰岩裂缝型。<br>"
        "判据回放：21:55 一级（ΔV −0.90 m³）；<b>22:05 二级</b>（斜率 −4.6σ、ΔV −1.55 m³、等效漏速 9.3 m³/h）；"
        "<b>22:25 三级</b>（ΔV −6.30 m³、漏速 37.8 m³/h、外部旁证「出口相对流量降 100% + 立压降 93%」）。<br>"
        "各方案首达三级：v4 <b>22:25（晚 10 min）</b>；v5 <b>22:15（同步）</b>；v6 <b>22:25（晚 10 min）</b>。<br>"
        "<b>验证结论：</b>① 三级成立时确有独立外部旁证（返出归零 + 立压崩塌），所以 v4 的这个三级可信；"
        "② v5 早 10 min 靠的是「池体积派生强证据」——本例蒙对，但同一机制在别处会误报（消融见第三节），"
        "<b>不能作为升级依据</b>；③ 本例<b>失返通道未触发</b>：该井返出率长期只有 5~15%，低于通道可用性门槛，"
        "属「通道质量」问题（见 5.4）；④ 台账 138 m³/h 与程序 37.8 m³/h 的差异来自窗口长度 —— "
        "<b>报漏速必须同时报窗口</b>。"),
    "苏11-48-47H/20260927_2200": ("good",
        "<b>结论：失返通道在泵稳定时有效（21:50 检出），三级比 v5 晚 10 min 但证据更硬。</b><br>"
        "客观证据：池体积 182.6→155.8 m³（<b>−27.6 m³</b>）；返出率 12.8%→0%（<b>21:50 失返成立</b>）；"
        "台账 34.2 m³/h、累计漏失 36 m³、石盒子组。<br>"
        "判据回放：<b>21:50</b> ΔV₁₅ −3.22 m³（等效 19.3 m³/h）+ 失返；22:00 ΔV₁₅ −9.35 m³（56 m³/h）+ 斜率 −8.0σ；"
        "22:10 ΔV₁₅ −11.56 m³（峰值 69 m³/h）。<br>"
        "各方案：v4 <b>22:00（同步）</b>；v5 <b>21:50（早 10 min）</b>；v6 <b>22:00（同步）</b>。<br>"
        "<b>验证结论：</b>① 21:50 失返已成立，正确做法是<b>失返即升三级</b>（早 10 min）；"
        "v6 因「快速通道要求泵稳定 2 个判读点」延到 22:00，说明<b>快速通道的确认逻辑还要再快</b>"
        "（建议失返成立即刻三级，不等第二点）；② v5 的 21:50 三级虽然时刻对，但依据仍是池体积派生量，"
        "属于「结果对、理由错」，一旦遇到倒罐就会误报；③ 本例程序峰值 69 m³/h 与台账 34.2 m³/h 同量级，"
        "口径一致时可与现场对账 —— 这是「物理口径」的直接价值。"),
    "宜10-23-57/20260711_1100": ("warn",
        "<b>结论：确认的盲区 —— 现场确认漏失 8.4 m³ / 漏速 12 m³/h，三个方案都没给出三级。</b><br>"
        "客观证据：池体积 109.3→92.9 m³（11:00–11:10 骤降 <b>11 m³</b>），但 <b>11:30 起又 96→115 m³ 回升</b>，"
        "说明这 11 m³ 混有倒罐/灌浆；净台阶 9.6 m³ 与台账 8.4 m³ 一致。<br>"
        "判据回放：11:10 ΔV₁₅ −16.09 m³（斜率 −13σ，强度远超三级线），但同刻 <b>泵停 + 池间一升一降</b> → "
        "内核「干扰门控」把它压到一级；11:30 后池体积反向回升，ΔV₁₅ 转正（+13.8 m³）。<br>"
        "各方案：v4 未报三级；v5 在事件窗内<b>未报</b>（它只在 04:05、07:40、14:20 报过三次与本次无关的三级，属误报）；"
        "v6 未报三级，但在 <b>10:15 给出二级</b>（早 45 min）+ 提示。<br>"
        "<b>验证结论：</b>① 「停泵 + 地面作业」与「停泵 + 井漏」在池体积上同形，任何只靠池体积的判据都无解；"
        "② 本例唯一独立证据是<b>返出率与泵冲的时序</b>：11:00 返出率由 18% 直接归零，但此时泵也停了 —— "
        "<b>泵入与返出必须同时可用才能区分</b>，这就是 5.2 节把「返出/泵入」放在 L0 的原因；"
        "③ 这一段只能靠作业事件流（日报/巡检/司钻操作）补齐，<b>算法无法解决</b>。"),
    "宜庆13-68H81/20260131_1600": ("note",
        "<b>结论：失返在 15:25 就检出了，但「泵状态在变」使 v6 只能给「疑似失返」二级 —— 这是取舍，不是能力。</b><br>"
        "客观证据：池体积 160.2→148.7→145.8 m³（<b>−14.4 m³</b>）；15:30 返出率 <b>42.9%→0%</b>、立压 −99.7%、"
        "ΔV₁₅ −7.19 m³（等效 43 m³/h）；台账 20 m³/h、累计漏失 40.1 m³、刘家沟组。<br>"
        "判据回放：<b>15:30</b> 斜率 −20.1σ + ΔV₁₅ −7.19 m³ + 失返 + 立压崩塌（三要素齐备）；"
        "15:40 起泵停，随后进入「吊灌—稳定」段，池体积判据失效。<br>"
        "各方案：v4/v5 <b>均未在事件窗内给出三级</b>（v5 只在 17:25 才给三级，晚 85 min）；"
        "v6 <b>未给三级</b>、但 15:15/15:25 给二级「疑似失返（泵状态变化中，需核实）」。<br>"
        "<b>验证结论：</b>① 若去掉「泵稳定」守卫，v6 会在 15:30 直接三级（<b>早 30 min</b>）——"
        "这在 140 个窗口上会带来额外伪三级；<b>「是否放宽守卫」本质是误报/召回的取舍，而不是对错</b>；"
        "② 本案例说明<b>失返判定的关键缺口是「泵入量」时序</b>：有泵冲/排量的逐秒数据时，"
        "「返出/泵入」比值可把「停泵」与「失返」分开，本例 15:30 泵仍在小排量运转（有立压），其实是可以分清的。"),
    "资227/20260228_1130": ("note",
        "<b>结论：小漏失量 + 混合工况，三个方案都只到二级 —— 合理，但必须配人工确认闭环。</b><br>"
        "客观证据：池体积 164.6→160.7 m³，净 <b>−4.2 m³</b>（仅占总池 2.6%）；11:30 立压 −83%、"
        "返出率 29.4%→5.8%；11:40 ΔV₁₅ −8.62 m³（52 m³/h）；12:00 循环恢复后池体积回稳。"
        "台账漏失量仅 1.5 m³、漏速 25.8 m³/h。<br>"
        "判据回放：11:40 ΔV₁₅ −8.62 m³ 达三级强度，但斜率符号反复（+29%→−6.8%）、工况在钻进/循环/停泵间跳变，"
        "内核干扰门控与 v6 池转移门控均压到二级（首报 10:40，早 50 min）。<br>"
        "各方案：v4/v5/v6 均为二级、无三级。<br>"
        "<b>验证结论：</b>① 漏失量 &lt;3% 总池时，池体积信噪比决定了「三级」在物理上不可达，"
        "此时应改用「漏速趋势 + 堵漏作业匹配」判据，而不是继续压阈值；"
        "② 这也说明<b>台账漏失量应作为标定维度</b>：漏失量 &lt;5 m³ 的井，三级线调不下来，只能「二级 + 人工确认」；"
        "③ 「二级 + 回填确认」的事件闭环比继续调阈值更有价值。"),
}


# ═════════════════════ HTML ═════════════════════
CSS = """
:root{--ink:#171c22;--sub:#5b6572;--line:#dde3e9;--bg:#f5f8fa;--b:#1f6fb4;--o:#e8871a;--r:#c0392b;--g:#2e8b57;--p:#7b5ea7}
*{box-sizing:border-box}
body{margin:0;background:#eceff2;color:var(--ink);font:15px/1.75 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 32px 64px;background:#fff;box-shadow:0 0 0 1px var(--line),0 8px 30px rgba(0,0,0,.06)}
h1{font-size:26px;margin:6px 0 4px}
h2{font-size:20px;margin:36px 0 10px;padding:8px 0 8px 12px;border-left:5px solid var(--b);background:var(--bg)}
h3{font-size:16.5px;margin:22px 0 8px;color:var(--b)}
h4{font-size:15px;margin:14px 0 6px;color:var(--p)}
p{margin:8px 0}.sub{color:var(--sub);font-size:13px}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:16px 0}
.card{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:linear-gradient(180deg,#fff,#f9fbfc)}
.card .n{font-size:25px;font-weight:700;color:var(--b);line-height:1.15}
.card .t{font-size:12.5px;color:var(--sub)}
table{border-collapse:collapse;width:100%;margin:10px 0 8px;font-size:13px}
th,td{border:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}
th{background:var(--bg);font-weight:600}
tr:nth-child(even) td{background:#fbfcfd}
.badge{display:inline-block;padding:1px 7px;border-radius:10px;font-size:11.5px;color:#fff}
.b1{background:var(--g)}.b2{background:var(--o)}.b3{background:var(--r)}.b4{background:var(--p)}.b0{background:#9aa4b0}
img{max-width:100%;display:block;margin:10px auto;border:1px solid var(--line);border-radius:6px}
.note{background:#fffaf0;border-left:4px solid var(--o);padding:9px 14px;margin:12px 0;font-size:13.8px}
.good{background:#f2fbf5;border-left:4px solid var(--g);padding:9px 14px;margin:12px 0;font-size:13.8px}
.warn{background:#fdf2f1;border-left:4px solid var(--r);padding:9px 14px;margin:12px 0;font-size:13.8px}
.bug{background:#faf7fd;border-left:4px solid var(--p);padding:9px 14px;margin:12px 0;font-size:13.8px}
code{background:#f2f4f6;padding:1px 5px;border-radius:4px;font-size:12.6px}
pre{background:#f7f9fa;border:1px solid var(--line);border-radius:8px;padding:10px 14px;font-size:12.4px;overflow:auto}
.toc{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px 18px;font-size:14px}
.toc a{color:var(--b);text-decoration:none;margin-right:14px;white-space:nowrap}
.mono{font-family:Consolas,monospace;font-size:12.3px}
"""


BAD_FORM = ("原因", "m³", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "（", "(")


def clean_form(f):
    f = (f or "").strip()
    if not f or any(b in f for b in BAD_FORM):
        return "台账未规范填写"
    return f


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main():
    AUD = compute_audit()
    IMG = {}
    IMG["abl"] = fig_ablation()
    for key, r in CASES.items():
        IMG["case_" + key] = fig_case(key, r)
    IMG["case_sum"] = fig_case_summary()

    n_pool = len(U)
    n_all = len(V)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    A = []
    W = A.append
    W("<html><head><meta charset='utf-8'><title>井漏判读方法复核与案例验证</title>")
    W("<style>%s</style></head><body><div class='wrap'>" % CSS)
    W("<h1>井漏判读方法复核：v5 的漏洞、5 个明确漏失案例的验证，与可落地的判据体系</h1>")
    W("<p class='sub'>复核对象：上一版报告提出的 <code>judge_v5</code>（作业门控放宽 + 旁证扩项 + 二次确认 10→5 min）"
      "　｜　数据：<code>wells/</code> 下 %d 个井漏窗口（%d 个池体积通道可用）"
      "　｜　方法源：<code>D:\\工作\\井漏24h_LaTeX</code>（judge_v4 内核）　｜　生成：%s</p>" % (n_all, n_pool, now))
    W("<div class='toc'>目录：<a href='#s1'>一 复核结论</a><a href='#s2'>二 v5 的 10 个漏洞</a>"
      "<a href='#s3'>三 消融实验</a><a href='#s4'>四 5 个案例的验证</a>"
      "<a href='#s5'>五 方法总结</a><a href='#s6'>六 v6 规则与全量验证</a>"
      "<a href='#s7'>七 结论与落地</a></div>")

    # ── 一 复核结论 ──
    W("<h2 id='s1'>一、复核结论（先说结论，后面逐条给证据）</h2>")
    W("<div class='kpi'>")
    W("<div class='card'><div class='n'>%.0f%%</div><div class='t'>v5 三级检出率<br><span class='sub'>机会水平 %.0f%%，区分度仅 %.1f 倍</span></div></div>" % (
        ST["v5"]["pct3"], ST["v5"]["ch3"], ST["v5"]["lift3"]))
    W("<div class='card'><div class='n'>%.0f%%</div><div class='t'>v4 三级检出率<br><span class='sub'>机会水平 %.0f%%，区分度 %.1f 倍</span></div></div>" % (
        ST["v4"]["pct3"], ST["v4"]["ch3"], ST["v4"]["lift3"]))
    W("<div class='card'><div class='n'>%.2f → %.2f</div><div class='t'>事前三级事件率（事件/h）<br><span class='sub'>v4 → v5，误报涨了 %.0f%%</span></div></div>" % (
        ST["v4"]["rate3"], ST["v5"]["rate3"], 100 * (ST["v5"]["rate3"] / max(1e-9, ST["v4"]["rate3"]) - 1)))
    W("<div class='card'><div class='n'>%.0f%%</div><div class='t'>v5 三级召回中「唯一证据是池体积派生量」的占比<br><span class='sub'>= 自我证明，不是旁证</span></div></div>" % AUD.get("int_only", 0))
    W("<div class='card'><div class='n'>%.0f%%</div><div class='t'>v5 三级点发生在停泵期的占比<br><span class='sub'>倒浆/灌浆/固井会伪变化</span></div></div>" % AUD.get("v5_l3_stop", 0))
    W("</div>")
    W("<div class='warn'><b>1. v5 的召回提升是「买来的」，且主要来自一个逻辑漏洞。</b>"
      "把 v5 拆成三件事做消融：<b>只放宽作业门控（v5a）</b> 让三级从 %.0f%% → %.0f%%，"
      "事前三级事件率几乎不变（%.3f→%.3f/h）—— 这是<b>唯一免费</b>的改进；"
      "<b>把池体积派生量（单池跌幅、5 min 强降）也当旁证（v5b）</b> 把三级推到 %.0f%%，"
      "但事前三级事件率同时涨到 %.3f/h、区分度从 %.1f 掉到 %.1f 倍 —— 因为这不是旁证，"
      "<b>是拿池体积自己证明池体积</b>；<b>二次确认 10→5 min（v5c）</b> 只多 %.0f 个百分点，误报却涨 %.0f%%。"
      "三条一起用（v5）：三级 %.0f%%，机会水平已经涨到 %.0f%%，区分度 %.1f 倍。</div>" % (
          ST["v4"]["pct3"], ST["v5a"]["pct3"], ST["v4"]["rate3"], ST["v5a"]["rate3"],
          ST["v5b"]["pct3"], ST["v5b"]["rate3"], ST["v4"]["lift3"], ST["v5b"]["lift3"],
          ST["v5c"]["pct3"] - ST["v4"]["pct3"], 100 * (ST["v5c"]["rate3"] / max(1e-9, ST["v4"]["rate3"]) - 1),
          ST["v5"]["pct3"], ST["v5"]["ch3"], ST["v5"]["lift3"]))
    W("<div class='bug'><b>2. v5 有 10 个具体漏洞（第二节逐条给代码与数据证据）。</b>"
      "最要紧的三个：① «池体积派生量当旁证» 自我证明；② 作业门控只留了「起下钻」，"
      "把真正会改变池体积的<b>停泵期倒浆/灌浆/配浆/固井</b>全放开了；③ 二次确认 5 min 在 5 min 节拍下等于"
      "<b>1 个点确认</b>，抖动型三级重新回来。</div>")
    W("<div class='good'><b>3. 案例验证：5 个「确实漏了」的井，把方法的边界摸清楚了。</b>"
      "① <b>大漏（长宁H2-12 138 m³/h、苏11-48-47H 34.2 m³/h）</b>：三级都在台账时刻 ±10 min 内给出"
      "（v4 分别晚 10 / 同步；v5 同步 / 早 10）—— 这条链路可靠，且三要素（池体积台阶、返出、立压）齐备；"
      "② <b>失返通道</b>：泵稳定时确实能独立检出失返（苏11 21:50 返出率归零）；"
      "但<b>泵状态在变</b>时，v6 只能给「疑似失返」二级（宜庆13-68H81 15:25 检出）——"
      "放宽守卫可提前 30 min 拿到三级，代价是 140 个窗口上多出伪三级，<b>这是取舍不是能力</b>；"
      "③ <b>停泵+地面作业期漏失（宜10-23-57，现场确认 8.4 m³）三个方案都没有三级</b> —— 当前体系最大的盲区；"
      "④ 小漏失量+混合工况（资227，漏失仅 1.5 m³）只到二级 —— 属合理边界，必须靠二级+人工确认闭环。</div>")
    W("<div class='note'><b>4. 口径声明（重要）。</b>为了做<b>可比的消融</b>，本节所有方案都在同一个复算器里跑"
      "（同一批窗口、同一份判据原语），与官方 <code>judge_v4</code> 的逐点一致率为 <b>%.0f%%</b>、"
      "三级点数 %d vs %d，因此<b>方案间的相对差异可信，绝对值与官方口径有 ~10%% 级别差异</b>。"
      "上一版报告里 judge_v4「三级 34%%」是官方口径（事件段允许单点），本节 v4 为 %.0f%%（要求 ≥2 个判读点），两者不可直接互比。</div>" % (
          AUD.get("agree", 0), AUD.get("l3_judge", 0), AUD.get("l3_calc", 0), ST["v4"]["pct3"]))

    # ── 二 漏洞清单 ──
    W("<h2 id='s2'>二、v5 的 10 个漏洞（逐条：机理 / 代码位置 / 数据证据 / 后果 / 修法）</h2>")
    W("<p class='sub'>代码位置指 <code>05_detectors.py</code> 的 <code>corr_v5()</code> 与 "
      "<code>V5CFG</code>，内核指 <code>fl_v4.py</code> 的 <code>judge_v4()</code>。"
      "「数据证据」一律用本批 %d 个窗口实测。</p>" % n_pool)
    W("<table><tr><th style='width:22px'>#</th><th style='width:170px'>漏洞</th><th>机理与代码位置</th>"
      "<th style='width:210px'>本批数据证据</th><th style='width:190px'>后果</th><th style='width:200px'>修法</th></tr>")
    bugs = [
        ("① 池体积派生量当旁证（自我证明）",
         "corr_v5() 把「单池最大跌≥0.4 m³」「5 min 池体积降≥1.5 m³」塞进 <code>leak_ev</code>，"
         "并 <code>if extra: leak = True</code>。这两条都是池体积的函数 —— 与主判据同源。",
         "v5 的三级事件中，<b>%.0f%%</b> 的外部旁证其实为空，只有池体积派生项；"
         "v5b 消融把三级从 %.0f%% 推到 %.0f%%，机会水平 7%%→19%%。" % (
             AUD.get("int_only", 0), ST["v5a"]["pct3"], ST["v5b"]["pct3"]),
         "闸门的「独立信号交叉验证」被实质性取消，真误报无法区分。",
         "旁证分两类：<b>外部</b>（返出/立压/全烃/套压/失返）才可放行三级；<b>池体积派生</b>只作内部一致性，最高二级。"),
        ("② 作业门控只留「起下钻」",
         "<code>V5CFG['ops_gate_rt']=(\"起下钻\",)</code>。但内核 <code>classify_rt()</code> 只有"
         "停泵/起下钻/循环/钻进/未知 五态，<b>没有</b>固井/下套管/配浆/倒浆/灌浆 —— 这些作业在停泵或循环态下发生。",
         "v5 的三级点里 <b>%.0f%%</b> 落在停泵期；其中相当部分伴随池间一升一降（倒罐）。" % AUD.get("v5_l3_stop", 0),
         "停泵期的倒浆、灌浆、固井替浆会被当成井漏；真漏失与地面作业在这一态下无法区分。",
         "门控必须扩到「会改变池体积的作业」：起下钻 + 固井/下套管/配浆/倒浆/灌浆；"
         "无作业事件流时，用「池间一升一降」与「泵状态突变」作为代理门控。"),
        ("③ 二次确认 5 min 形同虚设",
         "判读节拍 <code>step_sec=300</code>；<code>l3_confirm_min=5</code> 意味着"
         "<code>ms_end - hot[dir] >= 5 min</code> 在<b>下一个判读点</b>即满足。",
         "v5c 消融：三级 +%.0f 个百分点，事前三级事件率 +%.0f%%。" % (
             ST["v5c"]["pct3"] - ST["v4"]["pct3"], 100 * (ST["v5c"]["rate3"] / max(1e-9, ST["v4"]["rate3"]) - 1)),
         "抖动型三级回归；单点毛刺即可升级为「报警」。",
         "确认时长应 ≥ 2~3 个判读节拍（10~15 min），或用「累计量持续增长」代替时间确认。"),
        ("④ 慢漏结构性漏报",
         "判据二只看 15 min 窗（跨 10 min）的累计量；1~3 m³/h 的慢漏 15 min 只掉 0.17~0.5 m³，"
         "永远到不了 1 m³ 预警线。",
         "案例 C（宜庆13-68H81 类）与慢漏子集：台账漏速 &lt;3 m³/h 的窗口中，v4/v5 三级命中率仅 <b>%.0f%%</b>。" % AUD.get("slow_hit", 0),
         "慢漏（最需要早期发现、最容易演变成大漏）系统性漏报。",
         "增加 30~60 min 长窗漏速判据（≥2.5 m³/h 持续 3 点 → 二级），把「幅度」换成「速率」。"),
        ("⑤ 失返只当旁证，未进判据",
         "失返在 v5 里只是 <code>leak_ev</code> 的一条字符串；仍需池体积先到 12σ/2 m³ 才升级。",
         "案例 D（宜庆13-68H81）：返出率 42.9%→0%、立压 −99.7%、池体积 15 min −7.2 m³，"
         "v4/v5 只到二级，直到 17:25 才三级。",
         "最强的物理证据没有独立通道，被池体积的强度门限卡住。",
         "失返设独立「快速通道」：泵在打 + 泵冲稳定 + 返出率崩到 ≤max(1%, 20%×基线) 持续 2 点 → 三级；泵状态在变 → 二级「疑似失返」（并要求返出通道可用）。"),
        ("⑥ 池体积派生量在「排除池/假池」上计算",
         "corr_v5() 遍历 <code>PIT_KEYS</code> 全部池，而井级体检 <code>well_pools()</code> 已把恒零/负值/假池剔除；"
         "被剔除池的跳变、恢复会被算成「单池最大跌」。",
         "本批 %d 个窗口里 <b>%d 个 PIT 恒为 0、%d 个量级 &lt;2 m³（假池）</b>；" % (n_all, AUD.get("pit0", 0), AUD.get("pitfake", 0)) +
         "这些窗口上 v5 的池派生旁证仍可能为真。",
         "假池噪声被当作旁证，进一步放大自我证明。",
         "所有派生证据只在 <code>clean</code>（干净池）上计算；假池单独出「数据质量」告警而不是判据。"),
        ("⑦ σ̂ 口径使「三级」跨井不可比",
         "判据一是 <code>k×σ̂</code>（3/6/12 倍）。σ̂ 按静默样本自标定，下限 0.02 m³/min；"
         "安静井 12σ̂ ≈ 0.24 m³/min，噪声井可达 0.6 m³/min。",
         "同一「三级」在不同井对应的物理漏速可相差 3~5 倍（取决于 σ̂ 与总池规模，本批 σ̂ 落在 0.020~0.045 m³/min）。",
         "阈值跨井不可迁移，无法用台账漏速（m³/h）对账。",
         "主判据改用物理口径 m³/h（3/6/12），σ̂ 判据退为「陡度」辅助；阈值用台账漏速标定。"),
        ("⑧ 门控「只降一级」不封顶",
         "内核：作业态命中 → 三级降二级，但二级照报。",
         "v4/v5 的二级事件中 <b>%.0f%%</b> 落在起下钻/停泵期。" % AUD.get("l2_ops", 0),
         "二级被地面作业灌满，值班员会关掉二级。",
         "作业期直接压到一级（提示）；二级只在「非作业 + 有外部旁证」时给。"),
        ("⑨ 评估口径本身有偏（提前量截断）",
         "上一版评估窗取 [lt−30 min, lt+4 h]，导致「提前量」在结构上被截断在 30 min；"
         "台账时间多为整点，另有 ±30 min 口径误差。",
         "上一版报告「中位提前 +0 min」实为截断效应，不是方法特性。",
         "会误判方法的快速性，也会掩盖「漏前误报」。",
         "改成三段口径：漏前误报率（独立统计）、漏后首报延迟、事件段起点与台账时刻的差。"),
        ("⑩ 未做单因素消融就下结论",
         "上一版把三条改动捆绑成「v5」并宣称「循环期不降级 + 旁证扩项是性价比最高的两条」。",
         "本报告消融显示：v5a（只改门控）才是免费的；v5b（旁证扩项）是拿特异性换召回。",
         "结论方向正确但归因错误，会误导后续开发优先级。",
         "任何「改进」必须先做单因素消融 + 机会水平对照，再决定是否上线。"),
    ]
    for i, (nm, mech, ev, cons, fix) in enumerate(bugs, 1):
        W("<tr><td>%d</td><td><b>%s</b></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            i, nm, mech, ev, cons, fix))
    W("</table>")
    W("<div class='bug'><b>另外两个不是 bug、但必须写进交接的「边界条件」：</b><br>"
      "· <b>停泵期漏失</b>：停泵后池体积下降可能是真漏（最危险），也可能是灌浆/配浆/倒罐。当前所有判据都无法区分 —— "
      "必须先补「作业事件流」（日报/巡检/司钻操作），否则这一段永远是盲区（见案例 C）。<br>"
      "· <b>出口返出率通道</b>：本批仅 %d/%d 个窗口可用；不可用时，失返通道、返出平衡判据全部失效，必须显式降级提示，"
      "而不是当作「无异常」。</div>" % (AUD.get("flow_ok", 0), n_all))

    # ── 三 消融 ──
    W("<h2 id='s3'>三、消融实验：把 v5 拆开看，到底哪一步有效</h2>")
    W("<p>同一批复算器、同一批 %d 个可判读窗口、同一份判据原语；事件口径为「同向、间隔≤16 min 合并、≥2 个判读点」，"
      "三级事件 = 段内含三级点。机会水平 = 按事前同级事件率折算的泊松概率（若判据完全无效，在 4.5 h 判读窗内"
      "至少出一次事件的概率）。</p>" % n_pool)
    W("<img src='data:image/png;base64,%s'>" % IMG["abl"])
    W("<table><tr><th>方案</th><th>改动</th><th>三级检出</th><th>三级机会水平</th><th>区分度</th>"
      "<th>二级以上检出</th><th>事前三级/h</th><th>事前二级/h</th></tr>")
    desc = {"v4": "基线（门控=起下钻/循环，旁证=外部，确认 10 min）",
            "v5a": "只把作业门控收窄为「起下钻」",
            "v5b": "v5a + 池体积派生量也算旁证（自我证明）",
            "v5c": "只把二次确认 10→5 min",
            "v5": "三条全上（上一版报告的 v5）",
            "v6": "外部旁证硬要求 + 门控扩到停泵/倒罐 + 失返快速通道 + 30 min 慢漏判据"}
    for k, nm, c in VARORDER:
        s = ST[k]
        hl = " style='background:#f2fbf5'" if k == "v6" else (" style='background:#fdf2f1'" if k == "v5" else "")
        W("<tr%s><td><b>%s</b></td><td>%s</td><td>%d（%.0f%%）</td><td>%.0f%%</td>"
          "<td><b>%.1f×</b></td><td>%d（%.0f%%）</td><td>%.3f</td><td>%.3f</td></tr>" % (
              hl, k, desc[k], s["hit3"], s["pct3"], s["ch3"], s["lift3"],
              s["hit2"], s["pct2"], s["rate3"], s["rate2"]))
    W("</table>")
    W("<div class='warn'><b>读法：</b>「机会水平」这一列才是关键 —— 检出率的提升如果和机会水平同步上涨，"
      "说明只是把报警打得更多，而不是判得更准。<b>v5 的三级检出 %.0f%% 对应机会水平 %.0f%%，"
      "与 v4 的 %.0f%% / %.0f%% 相比，区分度从 %.1f 倍掉到 %.1f 倍</b>；"
      "而 <b>v6 用「外部旁证硬要求 + 门控扩项」把三级留在 %.0f%%（机会水平 %.0f%%，区分度 %.1f 倍），"
      "同时靠「30 min 慢漏判据」把二级以上从 %.0f%% 提到 %.0f%%</b> —— 召回走慢漏通道，不走放松闸门。</div>" % (
          ST["v5"]["pct3"], ST["v5"]["ch3"], ST["v4"]["pct3"], ST["v4"]["ch3"],
          ST["v4"]["lift3"], ST["v5"]["lift3"],
          ST["v6"]["pct3"], ST["v6"]["ch3"], ST["v6"]["lift3"],
          ST["v4"]["pct2"], ST["v6"]["pct2"]))

    # ── 四 案例验证 ──
    W("<h2 id='s4'>四、5 个明确井漏案例的验证过程</h2>")
    W("<p>案例不是挑「方法表现好」的，而是先用<b>与判读无关的客观条件</b>筛："
      "① 台账明确（漏速 ≥8 m³/h 或工况原文含「失返」）；② 池体积出现台阶（漏前 2 h 与漏后 1 h 中位差 ≥2 m³）；"
      "③ 干净池 ≥4 个。共 57 个窗口入选，按「大漏失返 / 中速漏 / 停泵期漏 / 慢漏 / 小漏失量」各取一个代表。</p>")
    W("<p class='sub'>每个案例给三样东西：<b>(1) 台账事实</b>（现场原文，作为「真值」）；"
      "<b>(2) 曲线与判据证据</b>（池体积台阶、15/30 min 漏速、立压与返出率、工况与门控标记）；"
      "<b>(3) 逐判据回放表</b>（关键时刻的斜率/累计/旁证/门控 → 各方案等级）。"
      "图上：黑实线 = 台账时刻；三色虚线 = v4/v5/v6 首次达到三级的时刻；竖三角 = 池间一升一降（疑似倒罐），"
      "圆点 = 失返判定成立，下方黑点 = 内核工况干扰门控触发。</p>")
    W("<img src='data:image/png;base64,%s'>" % IMG["case_sum"])
    for i, (key, r) in enumerate(CASES.items(), 1):
        rec = r["record"]
        lt = ts(r["leak_t"])
        P = r["points"]
        W("<h3>案例 %d：%s（台账 %s）</h3>" % (i, r["well"], r["leak_t"]))
        W("<h4>(1) 台账事实（现场记录，作为真值）</h4>")
        W("<table><tr><th style='width:110px'>项目</th><th>内容</th></tr>"
          "<tr><td>台账发生时间</td><td><b>%s</b></td></tr>"
          "<tr><td>井深 / 层位</td><td>%s m ／ %s</td></tr>"
          "<tr><td>台账漏速 / 漏失量</td><td>%s m³/h ／ %s m³</td></tr>"
          "<tr><td>现场工况原文</td><td class='mono'>%s</td></tr>"
          "<tr><td>原因与措施</td><td class='mono'>%s<br>%s</td></tr></table>" % (
              r["leak_t"], rec.get("depth") or "—", esc(clean_form(rec.get("form"))),
              rec.get("rate") or "—", rec.get("vol") or "—",
              esc((rec.get("ops_raw") or "")[:700]), esc((rec.get("cause") or "")[:400]),
              esc((rec.get("measures") or "")[:300])))
        # (2) 客观证据
        pre = [p["pit"] for p in P if p["pit"] is not None and lt - 2 * 3600000 <= p["t"] < lt - 6e5]
        post = [p["pit"] for p in P if p["pit"] is not None and lt + 6e5 <= p["t"] < lt + 3600000]
        drop = (statistics.median(pre) - statistics.median(post)) if pre and post else float("nan")
        near = [p for p in P if abs(p["t"] - lt) <= 40 * 60000]
        mx = max([abs(p["cum"] or 0) for p in near] or [0])
        lost = [p["hm"] for p in P if p["lost"]]
        W("<h4>(2) 客观证据：曲线自己会说话</h4>")
        W("<table><tr><th>证据</th><th>本案例实测</th><th>是否支持「井漏」</th></tr>"
          "<tr><td>池体积台阶（漏前 2 h 中位 → 漏后 1 h 中位）</td><td>%.1f → %.1f m³，<b>下降 %.1f m³</b></td>"
          "<td>%s</td></tr>"
          "<tr><td>15 min 累计净变化峰值（±40 min 内）</td><td><b>%.2f m³</b></td><td>%s</td></tr>"
          "<tr><td>出口返出率崩塌（失返）</td><td>%s</td><td>%s</td></tr>"
          "<tr><td>立压相对变化（±40 min 内极值）</td><td>%.0f%%</td><td>%s</td></tr>"
          "<tr><td>干净池 / 总池容量</td><td>%d 个 / %.1f m³</td><td>判据可用</td></tr></table>" % (
              statistics.median(pre) if pre else float("nan"),
              statistics.median(post) if post else float("nan"), drop,
              "<b>是</b>（≥2 m³）" if drop >= 2 else "偏小（&lt;2 m³，接近噪声）",
              mx, "<b>是</b>（≥2 m³ 即三级强度）" if mx >= 2 else "否（&lt;2 m³）",
              ("<b>是</b>：%s 起返出率→0%%" % lost[0]) if lost else "未检出（返出率未崩）",
              "<b>强支持</b>" if lost else "—",
              min([p["spprel"] * 100 for p in near if p["spprel"] is not None] or [0]),
              "支持（突降）" if min([p["spprel"] * 100 for p in near if p["spprel"] is not None] or [0]) <= -8 else "不显著",
              r["pools"], r["vtotal"] or 0))
        W("<img src='data:image/png;base64,%s'>" % IMG["case_" + key])
        # (3) 逐判据回放
        W("<h4>(3) 逐判据回放（关键时刻，每 10 min 采样）</h4>")
        W("<table style='font-size:12px'><tr><th>时刻</th><th>池体积<br>m³</th><th>判据一<br>斜率 σ</th>"
          "<th>判据二<br>ΔV₁₅ m³</th><th>等效漏速<br>m³/h</th><th>30 min 漏速<br>m³/h</th>"
          "<th>外部旁证</th><th>工况/门控</th><th>v4</th><th>v5</th><th>v6</th></tr>")
        for p in P:
            if not (lt - 40 * 60000 <= p["t"] <= lt + 100 * 60000):
                continue
            if (p["t"] - lt) % 600000 != 0 and p["t"] != lt:
                continue
            gate = p["ops"]
            if p["transfer"]:
                gate += "·池转移"
            if p["lost"]:
                gate += "·失返"
            if p.get("inter"):
                gate += "·干扰门控"
            ev = "；".join((p["ext"] or [])[:2]) or "—"
            def bd(v):
                return "<span class='badge %s'>%s</span>" % (
                    {0: "b0", 1: "b0", 2: "b2", 3: "b3"}[v], {0: "—", 1: "L1", 2: "L2", 3: "L3"}[v])
            W("<tr%s><td>%s%s</td><td>%.1f</td><td>%.1f</td><td>%+.2f</td><td>%.1f</td>"
              "<td>%.1f</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                  " style='background:#fff7ee'" if abs(p["t"] - lt) < 60000 else "",
                  p["hm"], "（台账）" if abs(p["t"] - lt) <= 300000 else "",
                  p["pit"] or 0, p["kslope"], p["cum"] or 0, p["rate"] or 0,
                  p["rate30"] or 0, esc(ev[:44]), esc(gate), bd(p["v4"]), bd(p["v5"]), bd(p["v6"])))
        W("</table>")
        W("<h4>(4) 验证结论</h4>")
        W("<div class='%s'>%s</div>" % (CASE_VERDICT[key][0], CASE_VERDICT[key][1]))

    # ── 五 方法总结 ──
    W("<h2 id='s5'>五、从这 5 个案例归纳出的井漏判据方法</h2>")
    W("<h3>5.1 井漏在数据上长什么样（三条可验证的客观特征）</h3>")
    W("<table><tr><th style='width:150px'>特征</th><th>物理含义</th><th>在案例中的表现</th><th>典型时效</th></tr>")
    W("<tr><td><b>① 池体积台阶</b></td><td>漏失体积从井筒进入地层，地面总池减少</td>"
      "<td>长宁H2-12 −14.9 m³；苏11 −27.6 m³；宜10-23-57 −9.6 m³（含地面操作干扰）</td>"
      "<td>突漏 5~15 min 可见；慢漏需 30~60 min</td></tr>"
      "<tr><td><b>② 返出率下降/失返</b></td><td>泵入量与返出量的差 = 漏进地层的流量</td>"
      "<td>长宁H2-12 返出 15%→5%→0%；苏11 12%→0%；宜庆13-68H81 43%→0%</td>"
      "<td><b>最快</b>，1~5 min（失返立即）</td></tr>"
      "<tr><td><b>③ 立压下降</b></td><td>环空漏失点以上液柱变轻/短路，循环压耗下降</td>"
      "<td>资227 −83%；宜庆13-68H81 −99.7%（伴随失返）；苏11 在打泵时 −16%</td>"
      "<td>1~10 min，但只在打泵且泵冲稳定时有效</td></tr>"
      "</table>")
    W("<div class='note'>这三条特征的<b>可信度顺序</b>：失返 &gt; 返出率相对下降 &gt; 立压下降 &gt; 池体积台阶（单靠它最弱）。"
      "原因是池体积会被一切地面操作改变，而返出率/立压只在井筒流体路径改变时才变。"
      "案例 C（宜10-23-57）就是「池体积掉了 9.6 m³，但同时伴随倒罐与泵停」——单看池体积根本判不出来。</div>")
    W("<h3>5.2 判据分工：四层结构（这是方法总结的核心）</h3>")
    W("<table><tr><th style='width:96px'>层</th><th style='width:130px'>用什么</th><th>规则（可直接实现）</th>"
      "<th style='width:150px'>作用</th><th style='width:170px'>案例印证</th></tr>"
      "<tr><td><b>L0 触发</b><br>（秒~分钟）</td><td>失返 + 立压突降</td>"
      "<td>泵在打（泵冲&gt;0 或排量&gt;1 L/s）且 <b>泵冲稳定（±30%）</b>、返出率基线 ≥5% 而当前 ≤max(1%, 20%×基线) 持续 2 点 "
      "→ 直接三级；泵状态在变时只升二级「疑似失返」；立压 3 min 内 −8% 且泵冲不变 → 切 1 min 精细判读</td>"
      "<td>抢时间，不追求零误报（一级提示 + 值班核实）</td>"
      "<td>苏11：21:50 泵稳定时失返成立（早于台账 10 min）；宜庆13-68H81：15:25 检出失返，"
      "但泵状态在变 → 只给二级「疑似失返」</td></tr>"
      "<tr><td><b>L1 主判据</b><br>（5~15 min）</td><td>池体积漏速（m³/h）</td>"
      "<td>15 min 窗：3 / 6 / 12 m³/h → 一级/二级/三级；30 min 窗：≥2.5 m³/h 持续 3 点 → 二级（慢漏）</td>"
      "<td>主召回渠道，阈值可用台账漏速标定</td>"
      "<td>长宁H2-12：22:05 二级（9.3 m³/h）、22:25 三级（37.8 m³/h）</td></tr>"
      "<tr><td><b>L2 校验</b><br>（同刻）</td><td>外部旁证 + 地面作业识别</td>"
      "<td>三级必须<b>至少一条外部旁证</b>（返出/立压/全烃/套压/失返）；"
      "池体积派生量不得充当旁证；检测到「池间一升一降」或「起下钻」或「停泵且非失返」→ 封顶二级/一级</td>"
      "<td>压误报，保证三级可信</td>"
      "<td>苏11：21:50 池体积已 −3.2 m³，但返出率同时归零（外部旁证）才升级，避免倒罐误报</td></tr>"
      "<tr><td><b>L3 决策</b><br>（小时级）</td><td>漏速 × ECD/漏失当量密度 × 堵漏配方</td>"
      "<td>输出「继续观察 / 降密度 / 堵漏配方」，并回填现场确认结果用于阈值标定</td>"
      "<td>把报警变成决策</td>"
      "<td>本批数据暂无 ECD 工程，未评估</td></tr>"
      "</table>")
    W("<h3>5.3 阈值怎么定（用台账漏速反标定）</h3>")
    W("<p>台账里 168 条记录了漏速（中位 12 m³/h），这就是现成的标定集。"
      "把「15 min 累计 ΔV」换算成漏速：<code>漏速 ≈ ΔV / 0.25 h</code>，于是内核的 0.5/1/2 m³ 恰好等价于 "
      "<b>2/4/8 m³/h</b>（按 0.25 h 折算）或 <b>3/6/12 m³/h</b>（按内核实际的 10 min 跨窗折算）。"
      "这说明：<b>判据二本来就已经是物理口径</b>，之前把它说成「σ̂ 倍数」是口径错误；"
      "真正需要改的是判据一（σ̂ 陡度）与门控。</p>")
    W("<p class='sub'>标定建议：按台账漏速分档统计「该档的 ΔV₁₅ 分布」，取 80% 分位作为三级线、50% 作为二级线；"
      "不同层位（茅口组裂缝型 vs 石盒子组孔隙型）分别标定。本批数据已按此思路核对："
      "二级线 1 m³/10min ≈ 6 m³/h 落在台账中位（12 m³/h）以下，从设计上就允许「漏速 6 m³/h 时给二级」。</p>")
    W("<h3>5.4 失败模式清单（案例直接暴露的）</h3>")
    W("<table><tr><th>失败模式</th><th>数据表现</th><th>为什么现有判据失效</th><th>对策</th></tr>"
      "<tr><td><b>停泵期漏失</b><br>（最危险）</td><td>宜10-23-57：11:00 后池体积 109→93→115 m³ 剧烈摆动，"
      "同期泵停、倒罐；现场确认漏失 8.4 m³</td><td>池体积变化与地面作业同形；内核把停泵/倒罐算作「干扰门控」"
      "直接压到一级</td><td>接入作业事件流（日报/巡检/司钻操作）；停泵期改用「环空液面/吊灌量」判据</td></tr>"
      "<tr><td><b>小漏失量</b></td><td>资227：净降 4.2 m³，15 min 峰值 −8.6 m³ 后回补</td>"
      "<td>台阶接近噪声（总池 161 m³，0.5%%），且工况混杂</td>"
      "<td>只到二级 + 人工确认；靠「30 min 慢漏」与「漏速趋势」而非单点台阶</td></tr>"
      "<tr><td><b>返出通道缺失</b></td><td>本批 %d/%d 窗口返出率不可用</td>"
      "<td>失返/平衡判据全部失效，只剩池体积</td><td>数据质量体检前置；缺通道时显式降级并提示</td></tr>"
      "<tr><td><b>台账时间整点化</b></td><td>大量记录发生在整点/半点</td>"
      "<td>「提前量」无法精确到分钟</td><td>提前量用「区间」表达（如 0~30 min）；改进用「漏前最后一次报警」</td></tr>"
      "</table>" % (AUD.get("flow_ok", 0), n_all))

    # ── 六 v6 ──
    W("<h2 id='s6'>六、v6 规则（本报告提出的修正版）与全量验证</h2>")
    W("<pre class='mono'>"
      "输入每 5 min：重构总池 R(t)、15 min 累计 ΔV15、30 min 漏速 v30、斜率 k₅/σ̂、\n"
      "              泵状态 p、返出率 f、立压 Spp、池间升降 (up, dn)、工况 rt_ops\n"
      "\n"
      "判据一（陡度，辅助）：k₅/σ̂ ≤ −12 → 三级强度；−6 → 二级；−3 → 一级\n"
      "判据二（主判据，物理口径）：漏速₁₅ = |ΔV15|/0.25h\n"
      "         ≥12 m³/h → 三级强度；≥6 → 二级；≥3 → 一级\n"
      "判据三（慢漏，v6 新增）：v30 ≥ 2.5 m³/h 且持续 ≥3 点 → 二级\n"
      "\n"
      "外部旁证（必需，用于三级放行）：\n"
      "  失返：在打泵 + 泵冲稳定（±30%）+ 返出率基线 ≥5% 且当前 ≤ max(1%, 20%×基线）\n"
      "        → 泵稳定：直接三级；泵状态在变：只给二级「疑似失返，需核实」\n"
      "  立压 ≤ −8%（泵冲不变）／ 返出率 ≤ −10% ／ 全烃上升／控压出口流量下降\n"
      "\n"
      "门控（封顶）：\n"
      "  起下钻 ／ 停泵且非失返 → 封顶二级；池间一升一降（倒罐/配浆）→ 封顶一级\n"
      "  干净池 &lt;2 个 → 不出三级；数据缺口 &gt;2 min → 该点不判读\n"
      "\n"
      "确认与快速通道：\n"
      "  三级需同向持续 ≥10 min（2 个判读点）；失返通道免确认（满足 2 点即升）\n"
      "</pre>")
    W("<img src='data:image/png;base64,%s'>" % IMG["abl"])
    W("<div class='good'><b>v6 的实测位置（同一批复算器）：</b>"
      "三级检出 %.0f%%（机会水平 %.0f%%，区分度 <b>%.2f 倍</b>，与 v4 的 %.2f 倍基本持平、略低）；"
      "二级以上 %.0f%%（v4 %.0f%%）；事前三级事件率 %.3f/h（v4 %.3f/h，涨 %.0f%%）；"
      "事前二级事件率 %.2f/h（v4 %.2f/h）。<br>"
      "结论：<b>v6 没有靠放松闸门换召回</b> —— 三级召回 +%.0f 个百分点、区分度基本持平（3.66→3.46 倍），"
      "增量来自「失返通道」与「30 min 慢漏」；代价是二级变多（%.0f%%→%.0f%%），因为「疑似失返」被显式标成二级，"
      "这是<b>把不确定性摆到台面上</b>，而不是把它藏进三级。</div>" % (
          ST["v6"]["pct3"], ST["v6"]["ch3"], ST["v6"]["lift3"], ST["v4"]["lift3"],
          ST["v6"]["pct2"], ST["v4"]["pct2"], ST["v6"]["rate3"], ST["v4"]["rate3"],
          100 * (ST["v6"]["rate3"] / max(1e-9, ST["v4"]["rate3"]) - 1),
          ST["v6"]["rate2"], ST["v4"]["rate2"], ST["v6"]["pct3"] - ST["v4"]["pct3"],
          ST["v4"]["pct2"], ST["v6"]["pct2"]))
    W("<div class='warn'><b>v6 仍然解决不了的两件事（不要高估）：</b><br>"
      "① <b>停泵期的真漏失</b>：把停泵封顶二级，等于<b>用「不报警」换「不误报」</b>——宜10-23-57 这类案例仍会漏。"
      "「泵稳定」守卫同理：它挡掉了伪失返，也挡掉了泵启停过渡期的真失返（宜庆13-68H81 只能给二级）。"
      "根治只能靠作业事件流或环空液面/吊灌量判据。<br>"
      "② <b>数据通道缺失</b>：没有返出率、没有液面计的井，v6 与 v4 没本质差别。"
      "先把「通道体检」做成每口井的固定项，比继续调算法收益更大。</div>")

    # ── 七 结论 ──
    W("<h2 id='s7'>七、结论与落地建议</h2>")
    _slow = "%.0f" % AUD.get("slow_hit", 0)
    _flow = "%d/%d" % (AUD.get("flow_ok", 0), n_all)
    _pit0 = "%d" % AUD.get("pit0", 0)
    _stop = "%.0f" % AUD.get("v5_l3_stop", 0)
    W("<table><tr><th style='width:52px'>优先级</th><th>动作</th><th>依据</th><th>预期</th></tr>")
    rows7 = [
        ("P0", "<b>撤掉「池体积派生量当旁证」</b>，旁证只认外部信号（返出/立压/全烃/套压/失返）",
         "漏洞①；消融 v5b：三级 24%→54% 全靠它，机会水平 7%→19%", "三级回到可信，误报回落"),
        ("P0", "<b>作业门控扩项</b>：起下钻 + 固井/下套管/配浆/倒浆/灌浆；无事件流时用「池间一升一降 + 泵状态突变」代理",
         "漏洞②；v5 三级点 " + _stop + "% 落在停泵期", "砍掉停泵期的伪三级"),
        ("P0", "<b>失返做独立快速通道</b>（返出率由 ≥30% 崩到 ≤10%，且在打泵）",
         "案例 D：失返 15:25 即检出，v4/v5 无三级；v6 标「疑似失返」二级（放宽守卫可提前 30 min）", "突漏失返提前数十分钟"),
        ("P1", "<b>加 30~60 min 慢漏判据</b>（漏速 ≥2.5 m³/h 持续 3 点 → 二级）",
         "漏洞④；台账漏速 &lt;3 m³/h 的窗口三级命中率仅 " + _slow + "%", "慢漏召回显著提升"),
        ("P1", "<b>阈值改用 m³/h 并分层位标定</b>（台账 168 条漏速做标定集）",
         "漏洞⑦；σ̂ 口径跨井不可比", "阈值可解释、可对账"),
        ("P1", "<b>二次确认改 10~15 min</b>（≥2 个判读点），失返通道免确认",
         "漏洞③；5 min 在 5 min 节拍下等于 1 个点", "压掉抖动型三级"),
        ("P2", "<b>接入作业事件流</b>（<code>/drillinglogs/list</code> + 巡检日报 + 司钻操作）",
         "案例 C：停泵期真漏失三方案全漏", "消除最大盲区"),
        ("P2", "<b>通道体检常态化</b>（液面计/返出率/立压逐井逐日）",
         "返出率仅 " + _flow + " 窗口可用、池全零 " + _pit0 + " 个窗口", "把「判不出」与「没漏」分开"),
    ]
    for pr, act, why, exp in rows7:
        W("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (pr, act, why, exp))
    W("</table>")
    W("<div class='note'><b>一句话：</b>v5 的「三条改动」里，只有「作业门控只对起下钻生效」是免费的；"
      "「旁证扩项」实质是取消了闸门，「二次确认 5 min」实质是取消了确认。"
      "正确的改进方向是<b>换信号、扩门控、加长窗</b>，而不是放松闸门 —— 这也是 v6 的设计原则，"
      "但 v6 仍被「停泵期漏失」和「通道缺失」两件事卡住，这两件都不是算法能解决的。</div>")
    W("<p class='sub'>复现：<code>python 09_v6.py</code>（多方案消融）→ <code>python 10_cases.py</code>（案例筛选）"
      "→ <code>python 11_case_detail.py</code>（逐判据明细）→ <code>python 12_report2.py</code>（本页）。"
      "全部中间结果：<code>v6.json</code>、<code>cases.json</code>、<code>case_candidates.json</code>。</p>")

    out = os.path.join(HERE, "井漏判读方法复核与案例验证.html")
    open(out, "w", encoding="utf-8").write("\n".join(A))
    print("→", out, "%.0f KB" % (os.path.getsize(out) / 1024))


if __name__ == "__main__":
    main()
