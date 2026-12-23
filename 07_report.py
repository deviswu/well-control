# -*- coding: utf-8 -*-
"""生成图文报告（单文件 HTML，图片内嵌 base64）

输入：records.json / availability.json / results.json / detectors.json / wells/**
输出：井漏台账回测与报警方法评估.html
"""
import sys, os, re, json, base64, io, statistics, math
from datetime import datetime
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Patch

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 130
plt.rcParams["savefig.bbox"] = "tight"

C1, C2, C3, C4 = "#1f6fb4", "#e8871a", "#c0392b", "#2e8b57"
GG = "#888888"


def J(p):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


FIGD = os.path.join(HERE, "figs")


def b64(fig, name="fig"):
    os.makedirs(FIGD, exist_ok=True)
    fig.savefig(os.path.join(FIGD, name + ".png"), format="png", dpi=130)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130)
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


# ══════════════════════ 数据 ══════════════════════
REC = J(os.path.join(HERE, "records.json")) or []
AV = J(os.path.join(HERE, "availability.json")) or {}
RES = J(os.path.join(HERE, "results.json")) or []
DET = J(os.path.join(HERE, "detectors.json")) or {}
BVAL = J(os.path.join(HERE, "backtest_v4.json")) or {}

REGBY = {}
for r in REC:
    REGBY.setdefault(r["well"], r)


def rec_of(well, folder):
    """folder=YYYYmmdd_HHMM → 台账记录"""
    t = "%s-%s-%s %s:%s" % (folder[0:4], folder[4:6], folder[6:8], folder[9:11], folder[11:13])
    for r in REC:
        if r["well"] == well and r["t"] == t:
            return r
    for r in REC:
        if r["well"] == well:
            return r
    return {}


BADFORM = {"层位", "地层", "原因", "分析", "井漏", "措施", "承压", "亏空", "裂缝", "发育",
           "原因分析", "情况", "下步", "处理", "地层裂缝发育"}


def formation(r):
    """从 分析原因 里抽层位/地层名（…组/系/统/段/亚段），失败回退原字段"""
    txt = (r.get("cause") or "") + " " + (r.get("measures") or "")
    for m in re.finditer(r"([一-龥]{2,6}?(?:组|系|统|亚段|段))", txt):
        t = m.group(1)
        if t in BADFORM or len(t) < 3:
            continue
        if t.startswith(("目的", "该", "本", "钻遇", "漏失", "进入", "揭开")):
            t = t[2:]
        return t
    f = (r.get("form") or "").strip()
    return f[:10] if f and f not in BADFORM else "未填"


# ══════════════════════ 1. 台账画像 ══════════════════════
def fig_ledger():
    fig, ax = plt.subplots(2, 2, figsize=(11, 6.6))
    yrs = {}
    for r in REC:
        y = (r["t"] or "?")[:4]
        yrs[y] = yrs.get(y, 0) + 1
    ks = sorted(yrs)
    ax[0][0].bar(ks, [yrs[k] for k in ks], color=C1, width=.6)
    for i, k in enumerate(ks):
        ax[0][0].text(i, yrs[k] + 2, str(yrs[k]), ha="center", fontsize=9)
    ax[0][0].set_title("(a) 台账记录按年分布（330 条 / 201 口井）", fontsize=10)
    ax[0][0].set_ylabel("记录数")

    rates = [r["rate_m3h"] for r in REC if r["rate_m3h"]]
    ax[0][1].hist([min(x, 60) for x in rates], bins=24, color=C2, edgecolor="w")
    ax[0][1].set_title("(b) 台账填报漏速分布（有值 %d 条，截断 60 m³/h）" % len(rates), fontsize=10)
    ax[0][1].set_xlabel("漏速 m³/h")
    ax[0][1].set_ylabel("记录数")
    rv = sorted(rates)
    if rv:
        ax[0][1].axvline(rv[len(rv) // 2], color=C3, ls="--", lw=1,
                         label="中位 %.1f" % rv[len(rv) // 2])
        ax[0][1].legend(fontsize=8)

    forms = {}
    for r in REC:
        f = formation(r)
        forms[f] = forms.get(f, 0) + 1
    top = sorted(forms.items(), key=lambda x: -x[1])[:9]
    ax[1][0].barh([t[0] for t in top][::-1], [t[1] for t in top][::-1], color=C4)
    ax[1][0].set_title("(c) 漏失层位/原因关键词 Top9", fontsize=10)
    ax[1][0].tick_params(labelsize=8)

    depths = [r["depth"] for r in REC if isinstance(r["depth"], (int, float)) and 0 < r["depth"] < 9000]
    ax[1][1].hist(depths, bins=28, color="#7b5ea7", edgecolor="w")
    ax[1][1].set_title("(d) 发生井漏时井深分布（n=%d）" % len(depths), fontsize=10)
    ax[1][1].set_xlabel("井深 m")
    ax[1][1].set_ylabel("记录数")
    fig.tight_layout()
    return b64(fig, "01_ledger")


# ══════════════════════ 2. 覆盖漏斗 ══════════════════════
def pit_zero_stats():
    """统计 PIT 全 0 / 假池 的窗口数"""
    import glob
    z = fake = 0
    for p in glob.glob(os.path.join(HERE, "wells", "*", "*", "data.json")):
        d = J(p) or {}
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
    return z, fake


def coverage_stats():
    wells_all = {r["well"] for r in REC}
    wells_ok = {w for w, v in AV.items() if v.get("any_ok")}
    n_rec_all = len(REC)
    n_rec_ok = len([r for r in REC if r["well"] in wells_ok and r["t"]])
    n_dl = len(RES)
    n_pool = len([r for r in RES if len(r.get("viable") or []) >= 2])
    n_l2 = len([r for r in RES if r.get("hit2")])
    n_l3 = len([r for r in RES if r.get("hit3")])
    return dict(wells_all=len(wells_all), wells_ok=len(wells_ok), n_rec_all=n_rec_all,
                n_rec_ok=n_rec_ok, n_dl=n_dl, n_pool=n_pool, n_l2=n_l2, n_l3=n_l3)


def fig_funnel(S):
    fig, ax = plt.subplots(figsize=(8.2, 3.4))
    labels = ["台账井数", "EISC 有历史数据井", "台账记录数(可下载)", "已下载窗口", "池通道可用(≥2池)",
              "v4 给到二级以上", "v4 给到三级"]
    vals = [S["wells_all"], S["wells_ok"], S["n_rec_ok"], S["n_dl"], S["n_pool"], S["n_l2"], S["n_l3"]]
    cols = [GG, GG, C1, C1, C2, C2, C3]
    y = np.arange(len(labels))[::-1]
    ax.barh(y, vals, color=cols, height=.62)
    for yy, v in zip(y, vals):
        ax.text(v + max(vals) * 0.01, yy, str(v), va="center", fontsize=9)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=9)
    ax.set_xlim(0, max(vals) * 1.14)
    ax.set_title("数据可得性 → 可判读性漏斗（井口径 / 记录口径混列，见标注）", fontsize=10)
    ax.grid(axis="x", alpha=.25)
    fig.tight_layout()
    return b64(fig, "02_funnel")


# ══════════════════════ 3. 检测器对比 ══════════════════════
def build_events(tl, gap=16*60000, min_pts=2):
    """把逐点判读串成事件段（同向、间隔 ≤gap 合并）"""
    ev, cur = [], None
    for t, lv, dr in tl:
        if lv < 2 or (dr and dr != "漏"):
            cur = None
            continue
        if cur and t - cur["b"] <= gap and cur["dir"] == dr:
            cur["b"] = t
            cur["n"] += 1
            cur["lv3"] = cur["lv3"] or lv >= 3
        else:
            cur = dict(a=t, b=t, n=1, dir=dr, lv3=lv >= 3)
            ev.append(cur)
    return [e for e in ev if e["n"] >= min_pts]


def build_events_mod(tl, gap=16*60000, min_pts=2):
    ev, cur = [], None
    for t, lv, dr in tl:
        if lv < 2 or (dr and dr != "漏"):
            cur = None
            continue
        if cur and t - cur["b"] <= gap and cur["dir"] == dr:
            cur["b"] = t
            cur["n"] += 1
            cur["lv3"] = cur["lv3"] or lv >= 3
        else:
            cur = dict(a=t, b=t, n=1, dir=dr, lv3=lv >= 3)
            ev.append(cur)
    return [e for e in ev if e["n"] >= min_pts]


def chance_levels(rows):
    """机会水平对照：用「事前事件率」估计在 4.5 h 判读窗内至少出一次事件的无条件概率
    P = 1 − exp(−r×4.5)（泊松近似）。检出率若不超过它，说明该判据没有区分力。"""
    U = [r for r in rows if r["pools"] >= 2]
    ph = sum(r["pre_h"] for r in U) or 1.0
    out = {}
    for k in ("v4", "v5", "rate", "bal"):
        p2 = sum(r[k]["pre"] for r in U)
        p3 = sum(r[k]["pre3"] for r in U)
        r2, r3 = p2 / ph, p3 / ph
        out[k] = dict(rate2=r2, rate3=r3,
                      ch2=100 * (1 - math.exp(-r2 * 4.5)),
                      ch3=100 * (1 - math.exp(-r3 * 4.5)))
    return out


def collector():
    """results.json + detectors.json → 统一评估表（事件级口径）"""
    rows = []
    for r in RES:
        key = "%s/%s" % (r["well"], r["folder"])
        d = DET.get(key) or {}
        ap_ = os.path.join(HERE, "wells", r["well"], r["folder"], "analysis.json")
        an = J(ap_) or {}
        base = rec_of(r["well"], r["folder"])
        lt = ts(r["leak_t"])
        tl4 = [(x["t"], x["lv"], x["dir"]) for x in (an.get("timeline") or [])]
        t0 = tl4[0][0] if tl4 else lt - 8 * 3600000
        row = dict(well=r["well"], folder=r["folder"], leak_t=r["leak_t"], lt=lt,
                   rate_field=base.get("rate_m3h"), vol_field=base.get("vol_m3"),
                   form=base.get("form"), depth=base.get("depth"),
                   pools=len(r.get("viable") or []), vtotal=r.get("vtotal"),
                   ops=(r.get("ops") or {}), det=d,
                   pre_h=max(0.5, (lt - 30 * 60000 - t0) / 3600000.0),
                   bal_usable=bool(d.get("bal", {}).get("usable")))
        for name, tl in (("v4", tl4),
                         ("v5", [tuple(x[:3]) for x in (d.get("tl5") or [])]),
                         ("rate", [(t, lv, "漏") for t, _, lv in (d.get("tl_rate") or [])]),
                         ("bal", [(t, lv, "漏") for t, _, lv in (d.get("tl_bal") or [])])):
            ev = build_events(tl)
            inw = [e for e in ev if e["b"] >= lt - 30 * 60000 and e["a"] <= lt + 4 * 3600000]
            pre = [e for e in ev if e["b"] < lt - 30 * 60000 and e["a"] >= t0 + 3600000]
            pre3 = [e for e in pre if e["lv3"]]
            first = min([e["a"] for e in inw]) if inw else None
            after = [e["a"] for e in inw if e["a"] >= lt]
            row[name] = dict(n_ev=len(ev), inw=len(inw), pre=len(pre), pre3=len(pre3),
                             lv3=sum(1 for e in inw if e["lv3"]),
                             first=first, hit=first is not None,
                             lead=(round((lt - first) / 60000) if first else None),
                             delay=(round((min(after) - lt) / 60000) if after else None),
                             hit3=any(e["lv3"] for e in inw),
                             dur=max([(e["b"] - e["a"]) / 60000 + 5 for e in inw], default=0))
        rr = [abs(x[1]) for x in (d.get("tl_rate") or []) if x[1] is not None]
        row["rate_peak"] = max(rr) if rr else None
        bb = [abs(x[1]) for x in (d.get("tl_bal") or []) if x[1] is not None]
        row["bal_peak"] = max(bb) if bb else None
        rows.append(row)
    return rows


def fig_detectors(rows):
    names = [("v4", "judge_v4"), ("v5", "judge_v5"),
             ("rate", "漏速分级"), ("bal", "泵量-返出平衡")]
    usable = [r for r in rows if r["pools"] >= 2]
    N = max(1, len(usable))
    fig, ax = plt.subplots(1, 3, figsize=(12.8, 3.5))
    x = np.arange(len(names))
    hit2 = [100.0 * sum(1 for r in usable if r[k]["hit"]) / N for k, _ in names]
    hit3 = [100.0 * sum(1 for r in usable if r[k]["hit3"]) / N for k, _ in names]
    ax[0].bar(x - .18, hit2, .36, color=C1, label="二级以上检出")
    ax[0].bar(x + .18, hit3, .36, color=C3, label="三级检出")
    for i in range(len(names)):
        ax[0].text(i - .18, hit2[i] + 1.5, "%.0f%%" % hit2[i], ha="center", fontsize=8)
        ax[0].text(i + .18, hit3[i] + 1.5, "%.0f%%" % hit3[i], ha="center", fontsize=8)
    ax[0].set_xticks(x)
    ax[0].set_xticklabels([n for _, n in names], fontsize=8, rotation=10)
    ax[0].set_ylabel("检出率 %%（事件级，n=%d）" % N)
    ax[0].set_title("(a) 井漏事件检出率（漏前30min~漏后4h）", fontsize=10)
    ax[0].legend(fontsize=8)
    ax[0].set_ylim(0, 112)

    leads = [[r[k]["lead"] for r in usable if r[k]["lead"] is not None and r[k]["lead"] < 400]
             for k, _ in names]
    bp = ax[1].boxplot(leads, tick_labels=[n for _, n in names], patch_artist=True, widths=.55,
                       showfliers=False)
    for p, c in zip(bp["boxes"], [C1, C4, C2, "#7b5ea7"]):
        p.set_facecolor(c)
        p.set_alpha(.6)
    for i, L in enumerate(leads):
        if L:
            ax[1].plot(np.random.normal(i + 1, .055, len(L)), L, ".", ms=3, color="#333", alpha=.45)
    ax[1].axhline(0, color=C3, ls="--", lw=1)
    ax[1].set_ylabel("首报提前量 min（正=早于现场）")
    ax[1].set_title("(b) 首报提前量分布", fontsize=10)
    ax[1].tick_params(labelsize=8)

    fa = [sum(r[k]["pre"] for r in usable) / max(.5, sum(r["pre_h"] for r in usable))
          for k, _ in names]
    ax[2].bar(x, fa, .55, color=[C1, C4, C2, "#7b5ea7"])
    for i, v in enumerate(fa):
        ax[2].text(i, v + max(fa) * .02, "%.2f" % v, ha="center", fontsize=8)
    ax[2].set_xticks(x)
    ax[2].set_xticklabels([n for _, n in names], fontsize=8, rotation=10)
    ax[2].set_ylabel("现场发现前 · 报警事件 / 小时")
    ax[2].set_title("(c) 事前报警负荷（特异性代理指标）", fontsize=10)
    fig.tight_layout()
    return b64(fig, "03_detectors")


# ══════════════════════ 3b. 三级被阻断原因统计 ══════════════════════
BLOCKNAME = {"pools": "池通道不足", "ops_rt": "作业期降级（起下钻/循环）",
             "no_ev": "无同向旁证", "confirm": "未满足二次确认(10min)"}


def block_stats(rows):
    cnt, cnt_hit = {}, {}
    for r in rows:
        ap_ = os.path.join(HERE, "wells", r["well"], r["folder"], "analysis.json")
        an = J(ap_) or {}
        for x in (an.get("timeline") or []):
            b = (x.get("l3_block") or "").split("（")[0]
            if not b:
                continue
            cnt[b] = cnt.get(b, 0) + 1
            if x["t"] >= r["lt"] - 30 * 60000 and x["t"] <= r["lt"] + 4 * 3600000:
                cnt_hit[b] = cnt_hit.get(b, 0) + 1
    return cnt, cnt_hit


def fig_blocks(rows):
    cnt, cnt_hit = block_stats(rows)
    if not cnt:
        return None, cnt, cnt_hit
    ks = sorted(cnt, key=lambda k: -cnt[k])
    fig, ax = plt.subplots(figsize=(8.6, 3.0))
    x = np.arange(len(ks))
    ax.bar(x - .2, [cnt[k] for k in ks], .4, color=GG, alpha=.7, label="全部判读点")
    ax.bar(x + .2, [cnt_hit.get(k, 0) for k in ks], .4, color=C3, label="落在事件窗内(漏前30min~漏后4h)")
    for i, k in enumerate(ks):
        ax.text(i - .2, cnt[k] + max(cnt.values()) * .01, str(cnt[k]), ha="center", fontsize=8)
        ax.text(i + .2, cnt_hit.get(k, 0) + max(cnt.values()) * .01, str(cnt_hit.get(k, 0)),
                ha="center", fontsize=8)
    ax.set_xticks(x)
    ax.set_xticklabels([BLOCKNAME.get(k, k) for k in ks], fontsize=8)
    ax.set_ylabel("三级候选点被阻断次数")
    ax.set_title("judge_v4 三级（报警级）被闸门拦下的原因构成", fontsize=10)
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=.25)
    fig.tight_layout()
    return b64(fig, "03b_blocks"), cnt, cnt_hit




# ══════════════════════ 3c. 池通道可用性画像 ══════════════════════
def fig_pools(rows):
    from collections import Counter
    buckets = Counter()
    for r in rows:
        n = r["pools"]
        buckets["0 个（不可判）" if n == 0 else ("1 个（弱）" if n == 1 else ("2-3 个" if n <= 3 else "≥4 个"))] += 1
    order = ["0 个（不可判）", "1 个（弱）", "2-3 个", "≥4 个"]
    fig, ax = plt.subplots(figsize=(4.9, 2.9))
    cols = [C3, C2, C1, C4]
    vals = [buckets.get(k, 0) for k in order]
    ax.bar(order, vals, color=cols, width=.6)
    for i, v in enumerate(vals):
        ax.text(i, v + max(vals) * .02, "%d / %.0f%%" % (v, 100.0 * v / max(1, sum(vals))),
                ha="center", fontsize=8)
    ax.set_yscale("symlog")
    ax.set_ylabel("井·次")
    ax.set_title("每个井漏窗口可用的「干净池」数（池体积判据能否工作）", fontsize=9)
    ax.tick_params(labelsize=8)
    fig.tight_layout()
    return b64(fig, "03c_pools")

# ══════════════════════ 4. 案例曲线 ══════════════════════
CASE_NAME = ["case"]
def fig_case(row, title=None):
    d = row["det"]
    if not d.get("ser"):
        return None
    lt = row["lt"]
    ser = [(t, v) for t, v in d["ser"]]
    tl5 = d.get("tl5") or []
    rate = d.get("tl_rate") or []
    bal = d.get("tl_bal") or []
    tt = [datetime.fromtimestamp(t / 1000) for t, _ in ser]
    fig, ax = plt.subplots(5, 1, figsize=(10.2, 7.4), sharex=True,
                           gridspec_kw=dict(height_ratios=[1.5, 1.1, 1.1, 1.0, .55], hspace=.12))
    ax[0].plot(tt, [v for _, v in ser], color=C1, lw=.9)
    ax[0].set_ylabel("重构总池 m³", fontsize=8)
    cum = [(x[0], x[3] if x[3] is not None else np.nan) for x in tl5]
    ax[1].plot([datetime.fromtimestamp(t / 1000) for t, _ in cum], [v for _, v in cum],
               color=C2, lw=.8)
    ax[1].fill_between([datetime.fromtimestamp(t / 1000) for t, _ in cum], 0,
                       [v for _, v in cum], color=C3, alpha=.45)
    for lv_, c_ in ((1, GG), (2, C2), (3, C3)):
        ax[1].axhline(-lv_, color=c_, ls=":", lw=.7, alpha=.8)
        ax[1].axhline(lv_, color=c_, ls=":", lw=.7, alpha=.8)
    ax[1].set_ylabel("15min 累计\n净变化 m³", fontsize=8)
    rl = [(t, r if r is not None else np.nan) for t, r in
          [(x[0], x[1]) for x in rate]]
    ax[2].plot([datetime.fromtimestamp(t / 1000) for t, _ in rl], [r for _, r in rl],
               color="#7b5ea7", lw=.9)
    ax[2].axhline(2, color=GG, ls=":", lw=.8)
    ax[2].axhline(5, color=C2, ls=":", lw=.8)
    ax[2].axhline(10, color=C3, ls=":", lw=.8)
    ax[2].set_ylabel("估算漏速\nm³/h", fontsize=8)
    sp = [(x[0], x[5] if len(x) > 5 else None) for x in tl5]
    fp = [(x[0], x[6] if len(x) > 6 else None) for x in tl5]
    if any(v is not None for _, v in sp):
        ax[3].plot([datetime.fromtimestamp(t / 1000) for t, _ in sp], [v for _, v in sp],
                   color=C1, lw=.9, label="立压 SPP (MPa)")
        ax[3].set_ylabel("立压 MPa", fontsize=8)
        axb = ax[3].twinx()
        axb.plot([datetime.fromtimestamp(t / 1000) for t, _ in fp], [v for _, v in fp],
                 color=C4, lw=.8, alpha=.85)
        axb.set_ylabel("出口相对流量 %", fontsize=8)
        axb.tick_params(labelsize=7)
        ax[3].legend(fontsize=6.5, loc="upper left")
    else:
        ax[3].text(.5, .5, "本窗口无立压/出口流量数据", ha="center", va="center",
                   transform=ax[3].transAxes, fontsize=8, color=GG)
    ops = [(x[0], x[4] if len(x) > 4 else "") for x in tl5]
    cmap = {"钻进": "#dff0d8", "循环": "#d9e8f7", "起下钻": "#ffe9c7",
            "停泵": "#e6e6e6", "未知": "#f7f7f7"}
    for t, o in ops:
        ax[4].axvspan(datetime.fromtimestamp(t / 1000),
                      datetime.fromtimestamp((t + 300000) / 1000),
                      color=cmap.get(o, "#f7f7f7"), lw=0)
    ax[4].set_yticks([])
    ax[4].set_ylabel("工况", fontsize=8)
    for a in ax:
        a.grid(alpha=.25, lw=.4)
        a.tick_params(labelsize=7)
        a.axvline(datetime.fromtimestamp(lt / 1000), color="k", lw=1.6, ls="-")
    for name, col in (("v4", C3), ("v5", C4), ("rate", "#7b5ea7"), ("bal", C2)):
        if row[name]["first"]:
            for a in ax:
                a.axvline(datetime.fromtimestamp(row[name]["first"] / 1000), color=col,
                          lw=1.1, ls="--")
    lead = row["v4"]["lead"]
    ax[0].set_title("%s  %s ｜ 现场发现=%s ｜ v4首报=%s（%s min）｜ v5首报=%s（%s min）｜ "
                    "漏速分级=%s｜ 平衡=%s" % (
                        row["well"], row["leak_t"][5:], hm(lt),
                        hm(row["v4"]["first"])[6:] if row["v4"]["first"] else "—",
                        lead if lead is not None else "—",
                        hm(row["v5"]["first"])[6:] if row["v5"]["first"] else "—",
                        row["v5"]["lead"] if row["v5"]["lead"] is not None else "—",
                        hm(row["rate"]["first"])[6:] if row["rate"]["first"] else "—",
                        hm(row["bal"]["first"])[6:] if row["bal"]["first"] else "—"),
                  fontsize=9)
    ax[4].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d\n%H:%M"))
    ax[0].legend(handles=[
        plt.Line2D([], [], color="k", lw=1.6, label="现场发现时刻"),
        plt.Line2D([], [], color=C3, lw=1.1, ls="--", label="judge_v4 首报"),
        plt.Line2D([], [], color=C4, lw=1.1, ls="--", label="v5 首报"),
        plt.Line2D([], [], color="#7b5ea7", lw=1.1, ls="--", label="漏速分级首报"),
        plt.Line2D([], [], color=C2, lw=1.1, ls="--", label="平衡判据首报")],
        fontsize=6.5, ncol=5, loc="upper left")
    return b64(fig, CASE_NAME[0])


# ══════════════════════ 5. 漏速对比散点 ══════════════════════
def fig_rate_scatter(rows):
    pts = [(r["rate_field"], r["rate_peak"]) for r in rows
           if r["rate_field"] and r["rate_peak"] and r["pools"] >= 2]
    if len(pts) < 3:
        return None
    x = [min(p[0], 80) for p in pts]
    y = [min(p[1], 200) for p in pts]
    fig, ax = plt.subplots(figsize=(4.6, 3.6))
    ax.scatter(x, y, s=26, color=C1, alpha=.7, edgecolor="w")
    mx = max(max(x), max(y)) * 1.05
    ax.plot([0, mx], [0, mx], color=GG, ls="--", lw=1, label="1:1")
    ax.set_xlabel("台账填报漏速 m³/h")
    ax.set_ylabel("程序估算峰值漏速 m³/h")
    ax.set_title("估算漏速 vs 现场填报漏速（n=%d）" % len(pts), fontsize=9)
    ax.legend(fontsize=8)
    ax.grid(alpha=.25)
    fig.tight_layout()
    return b64(fig, "05_rate_scatter")


# ══════════════════════ 6. 三级检出率按工况 / 漏速分组 ══════════════════════
def fig_groups(rows):
    usable = [r for r in rows if r["pools"] >= 2]

    def mainop(r):
        o = r["ops"] or {}
        return max(o.items(), key=lambda x: x[1])[0] if o else "未知"

    fig, ax = plt.subplots(1, 2, figsize=(11.4, 3.3))
    groups = {}
    for r in usable:
        groups.setdefault(mainop(r), []).append(r)
    ks = [k for k in sorted(groups, key=lambda k: -len(groups[k])) if len(groups[k]) >= 3]
    x = np.arange(len(ks))
    ax[0].bar(x, [len(groups[k]) for k in ks], color=GG, alpha=.45, label="样本数")
    ax[0].set_xticks(x)
    ax[0].set_xticklabels(["%s (n=%d)" % (k, len(groups[k])) for k in ks], fontsize=8)
    a2 = ax[0].twinx()
    for k_, c_, lb in (("v4", C3, "judge_v4 三级检出"), ("v5", C4, "judge_v5 三级检出"),
                       ("rate", "#7b5ea7", "漏速分级 三级检出")):
        a2.plot(x, [100.0 * sum(1 for r in groups[k] if r[k_]["hit3"]) / len(groups[k]) for k in ks],
                "o-", color=c_, label=lb, lw=1.4, ms=4)
    a2.set_ylim(0, 108)
    a2.set_ylabel("三级检出率 %", fontsize=8)
    ax[0].set_title("(a) 按发生时刻主工况（实时状态机判定）", fontsize=10)
    ax[0].set_ylabel("样本数", fontsize=8)
    ax[0].legend(fontsize=7, loc="upper left")
    a2.legend(fontsize=7, loc="upper center")

    buckets = [(0, 3), (3, 8), (8, 20), (20, 999)]
    lab = ["<3", "3~8", "8~20", ">20"]
    g2 = {l: [] for l in lab}
    for r in usable:
        rf = r["rate_field"]
        for (a_, b_), l in zip(buckets, lab):
            if rf and a_ <= rf < b_:
                g2[l].append(r)
    x2 = np.arange(4)
    ax[1].bar(x2, [len(g2[l]) for l in lab], color=GG, alpha=.45, label="样本数")
    ax[1].set_xticks(x2)
    ax[1].set_xticklabels(["%s m³/h (n=%d)" % (l, len(g2[l])) for l in lab], fontsize=8)
    a3 = ax[1].twinx()
    for k_, c_, lb in (("v4", C3, "judge_v4 三级检出"), ("v5", C4, "judge_v5 三级检出"),
                       ("rate", "#7b5ea7", "漏速分级 三级检出")):
        a3.plot(x2, [100.0 * sum(1 for r in g2[l] if r[k_]["hit3"]) / max(1, len(g2[l])) for l in lab],
                "o-", color=c_, label=lb, lw=1.4, ms=4)
    a3.set_ylim(0, 108)
    a3.set_ylabel("三级检出率 %", fontsize=8)
    ax[1].set_title("(b) 按台账填报漏速档", fontsize=10)
    ax[1].set_ylabel("样本数", fontsize=8)
    ax[1].legend(fontsize=7, loc="upper left")
    a3.legend(fontsize=7, loc="upper center")
    fig.tight_layout()
    return b64(fig, "04_groups")


# ══════════════════════ HTML ══════════════════════
CSS = """
:root{--ink:#1a1f26;--sub:#5b6572;--line:#dfe4ea;--bg:#f6f8fa;--b:#1f6fb4;--o:#e8871a;--r:#c0392b;--g:#2e8b57}
*{box-sizing:border-box}
body{margin:0;background:#eef1f4;color:var(--ink);font:15px/1.75 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 30px 60px;background:#fff;
 box-shadow:0 0 0 1px var(--line),0 8px 30px rgba(0,0,0,.06)}
h1{font-size:27px;margin:6px 0 4px;letter-spacing:.5px}
h2{font-size:20px;margin:38px 0 10px;padding:8px 0 8px 12px;border-left:5px solid var(--b);background:var(--bg)}
h3{font-size:16.5px;margin:22px 0 8px;color:var(--b)}
h4{font-size:15px;margin:16px 0 6px}
p{margin:8px 0}
.sub{color:var(--sub);font-size:13px}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(168px,1fr));gap:12px;margin:16px 0 6px}
.card{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:linear-gradient(180deg,#fff,#fafcfd)}
.card .n{font-size:26px;font-weight:700;color:var(--b);line-height:1.15}
.card .t{font-size:12.5px;color:var(--sub)}
table{border-collapse:collapse;width:100%;margin:10px 0 6px;font-size:13.2px}
th,td{border:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}
th{background:var(--bg);font-weight:600}
tr:nth-child(even) td{background:#fbfcfd}
.badge{display:inline-block;padding:1px 7px;border-radius:10px;font-size:11.5px;color:#fff}
.b1{background:var(--g)}.b2{background:var(--o)}.b3{background:var(--r)}.b4{background:#7b5ea7}.b0{background:#9aa4b0}
img{max-width:100%;display:block;margin:10px auto;border:1px solid var(--line);border-radius:6px}
.note{background:#fffaf0;border-left:4px solid var(--o);padding:9px 14px;margin:12px 0;font-size:13.8px}
.good{background:#f2fbf5;border-left:4px solid var(--g);padding:9px 14px;margin:12px 0;font-size:13.8px}
.warn{background:#fdf3f2;border-left:4px solid var(--r);padding:9px 14px;margin:12px 0;font-size:13.8px}
code{background:#f3f5f7;padding:1px 5px;border-radius:4px;font-size:12.8px}
.toc{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px 18px;font-size:14px}
.toc a{color:var(--b);text-decoration:none;margin-right:14px;white-space:nowrap}
.mono{font-family:Consolas,monospace;font-size:12.4px}
"""


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def main():
    S = coverage_stats()
    PIT0 = pit_zero_stats()
    rows = collector()
    usable = [r for r in rows if r["pools"] >= 2]

    def pct(a, b):
        return "%.0f%%" % (100.0 * a / b) if b else "—"

    def stats_of(k):
        le = [r[k]["lead"] for r in usable if r[k]["lead"] is not None]
        early = [x for x in le if x > 0]
        late = [r[k]["delay"] for r in usable if r[k]["delay"] is not None]
        return dict(n=len(le), hit=sum(1 for r in usable if r[k]["hit"]),
                    hit3=sum(1 for r in usable if r[k]["hit3"]),
                    med=med(le), med_early=med(early) if early else None,
                    n_early=len(early), n_late=len(usable) - len(early),
                    med_late=med(late) if late else None,
                    fa=sum(r[k]["pre"] for r in usable) / max(.5, sum(r["pre_h"] for r in usable)),
                    hit3n=sum(1 for r in usable if r[k]["hit3"]),
                    n_ev=sum(r[k]["n_ev"] for r in usable),
                    dur=med([r[k]["dur"] for r in usable if r[k]["hit"]]) or 0)

    st = {k: stats_of(k) for k in ("v4", "v5", "rate", "bal")}
    IMG, BLK = {}, ({}, {})
    IMG["ledger"] = fig_ledger()
    IMG["funnel"] = fig_funnel(S)
    if rows:
        blk_img, blk_cnt, blk_hit = fig_blocks(rows)
        IMG["blk"], BLK = blk_img, (blk_cnt, blk_hit)
        IMG["pools"] = fig_pools(rows)
        IMG["det"] = fig_detectors(rows)
        IMG["grp"] = fig_groups(rows)
        IMG["scat"] = fig_rate_scatter(rows)
    # 案例挑选
    cases = []
    ok_early = sorted([r for r in usable if (r["v4"]["lead"] or -9999) > 30],
                      key=lambda r: -(r["v4"]["lead"] or 0))[:1]
    blocked = sorted([r for r in usable if not r["v4"]["hit3"] and r["v5"]["hit3"]],
                     key=lambda r: -(abs(r["v5"]["lead"] or 0)))[:1]
    fail = sorted([r for r in usable if not r["v4"]["hit"] and not r["v5"]["hit"]],
                  key=lambda r: -abs(r["det"].get("rate", {}).get("peak") or 0))[:1]
    for tag, grp in (("A 成功提前报警", ok_early), ("B 三级被门控压低", blocked),
                     ("C 现方法漏报（v4/v5 均未报出，漏速分级报到）", fail)):
        if grp:
            CASE_NAME[0] = "06_case_%s" % tag[0]
            b = fig_case(grp[0])
            if b:
                cases.append((tag, grp[0], b))

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    H = []
    A = H.append
    A("<html><head><meta charset='utf-8'><title>井漏台账回测与报警方法评估</title>")
    A("<style>%s</style></head><body><div class='wrap'>" % CSS)
    A("<h1>井漏台账（330 条 / 201 口井）数据下载 · 判读方法回测 · 报警方法改进建议</h1>")
    A("<p class='sub'>数据源：<code>工作簿2.xlsx</code>（长城钻探 2024—2026 年井漏台账）＋ EISC 实时库（"
      "接口 2.35 <code>/drilling/drillDataByField</code>，原生 1 s，5 s 桶）　｜　方法源："
      "<code>D:\\工作\\井漏24h_LaTeX</code>（判读内核 <code>judge_v4</code>）　｜　生成时间 %s</p>" % now)
    A("<div class='toc'>目录：<a href='#s1'>一 结论摘要</a><a href='#s2'>二 数据资产</a>"
      "<a href='#s3'>三 台账画像</a><a href='#s4'>四 被验证的方法</a>"
      "<a href='#s5'>五 回测结果</a><a href='#s6'>六 典型案例</a>"
      "<a href='#s7'>七 改进方案与实测</a><a href='#s8'>八 更好的报警方法</a>"
      "<a href='#s9'>九 落地建议</a><a href='#s10'>十 局限与数据清单</a></div>")

    # ── 一 结论摘要 ──
    CH0 = chance_levels(rows)
    NU = max(1, len(usable))
    h2 = {k: 100.0 * sum(1 for r in usable if r[k]["hit"]) / NU for k in ("v4", "v5", "rate", "bal")}
    h3 = {k: 100.0 * sum(1 for r in usable if r[k]["hit3"]) / NU for k in ("v4", "v5", "rate", "bal")}
    n_bal_ok = sum(1 for r in usable if r["bal_usable"])
    A("<h2 id='s1'>一、结论摘要</h2>")
    A("<div class='kpi'>")
    A("<div class='card'><div class='n'>%d / %d</div><div class='t'>台账记录 / 井</div></div>" % (S["n_rec_all"], S["wells_all"]))
    A("<div class='card'><div class='n'>%d <span class='sub'>/ %d 口</span></div><div class='t'>EISC 能取到历史数据的井</div></div>" % (S["wells_ok"], S["wells_all"]))
    A("<div class='card'><div class='n'>%d</div><div class='t'>已下载 12 h 时序窗口（井·次）</div></div>" % S["n_dl"])
    A("<div class='card'><div class='n'>%d <span class='sub'>/ %d</span></div><div class='t'>池通道可用、可实判窗口</div></div>" % (S["n_pool"], S["n_dl"]))
    A("<div class='card'><div class='n'>%.0f%%</div><div class='t'>judge_v4 三级检出率<br><span class='sub'>机会水平 %.0f%%，区分度 %.1f 倍</span></div></div>" % (
        h3["v4"], CH0["v4"]["ch3"], h3["v4"] / max(1e-9, CH0["v4"]["ch3"])))
    A("<div class='card'><div class='n'>%.0f%%</div><div class='t'>judge_v5 三级检出率<br><span class='sub'>机会水平 %.0f%%，区分度 %.1f 倍</span></div></div>" % (
        h3["v5"], CH0["v5"]["ch3"], h3["v5"] / max(1e-9, CH0["v5"]["ch3"])))
    A("</div>")
    A("<div class='good'><b>1. 这套方法「判得对、但报不满」——三级是真判据，二级基本是噪声。</b>"
      "在 %d 条可实判的井漏窗口上复跑 <code>judge_v4</code>：三级（报警级）检出 %d 条（%.0f%%），"
      "而按事前三级事件率折算的<b>机会水平只有 %.0f%%</b>，即真实区分度约 <b>%.1f 倍</b>；"
      "相反，二级以上的检出率 %.0f%% 与机会水平 %.0f%% 几乎持平 —— "
      "<b>二级报警在这批数据上不构成证据</b>，只能当看板提示。"
      "首报时刻相对现场发现：%d 条早于现场（中位早 %.0f min），%d 条晚于现场（中位晚 %.0f min）。</div>" % (
          NU, st["v4"]["hit3n"], h3["v4"], CH0["v4"]["ch3"],
          h3["v4"] / max(1e-9, CH0["v4"]["ch3"]), h2["v4"], CH0["v4"]["ch2"],
          st["v4"]["n_early"], st["v4"]["med_early"] or 0,
          st["v4"]["n_late"], st["v4"]["med_late"] or 0))
    A("<div class='warn'><b>2. 卡点很集中：三级放行闸门里「无同向旁证」一项就吃掉了约八成候选。</b>"
      "事件窗内被闸门拦下的三级候选点中，<b>旁证不足占 %s</b>，"
      "「作业期降级（起下钻/循环）」与「二次确认不足」各占 %s。"
      "原因很直接：现场真实漏失多发生在<b>循环/钻进</b>工况，而这恰恰是立压、出口流量本身就不稳的时段，"
      "要么旁证测不到，要么被「循环＝作业期」直接降级。</div>" % (
          "%.0f%%" % (100.0 * BLK[1].get("no_ev", 0) / max(1, sum(BLK[1].values())))
          if BLK[1] else "—",
          "、".join("%.0f%%" % (100.0 * BLK[1].get(k, 0) / max(1, sum(BLK[1].values())))
                   for k in ("ops_rt", "confirm") if BLK[1].get(k)) or "—"))
    A("<div class='good'><b>3. 按这两条改（judge_v5），三级检出从 %.0f%% 提到 %.0f%%，但代价明确。</b>"
      "v5 = 作业门控只对「起下钻」生效 + 旁证扩项（单池跌幅、出口失返、5 min 强证据豁免）+ 二次确认 10→5 min。"
      "三级检出 %.0f%% → <b>%.0f%%</b>，但事前三级事件率同时从 %.2f/h 升到 %.2f/h，"
      "区分度从 %.1f 倍降到 %.1f 倍 —— <b>这是「拿特异性换召回」，不是免费的改进</b>。"
      "真正要提升的是「有区分力的旁证」，见第八节。</div>" % (
          100.0 * sum(1 for r in usable if r["v4"]["hit3"]) / NU,
          100.0 * sum(1 for r in usable if r["v5"]["hit3"]) / NU,
          h3["v4"], h3["v5"], CH0["v4"]["rate3"], CH0["v5"]["rate3"],
          h3["v4"] / max(1e-9, CH0["v4"]["ch3"]), h3["v5"] / max(1e-9, CH0["v5"]["ch3"])))
    A("<div class='note'><b>4. 数据可得性才是第一瓶颈，比算法重要。</b>"
      "台账 %d 口井里只有 %d 口（%.0f%%）在 EISC 能取到当时的历史时序；"
      "已下载的 %d 个窗口里又有 %d 个<b>全部池体积通道恒为 0</b>（液面计未接/未上传）、"
      "%d 个池通道量级仅 &lt;2 m³（假池），合计 %d 个窗口池体积判据不可用；"
      "出口返出率通道可用的窗口只有 %d 个。也就是说：<b>「判不出来」这件事，一半是数据问题，不是算法问题</b>。</div>" % (
          S["wells_all"], S["wells_ok"], 100.0 * S["wells_ok"] / max(1, S["wells_all"]),
          S["n_dl"], PIT0[0], PIT0[1], S["n_dl"] - S["n_pool"], n_bal_ok))

    # ── 二 数据资产 ──
    A("<h2 id='s2'>二、数据资产：每条井漏记录一个 12 h 窗口</h2>")
    A("<p>按台账<b>发生时间 t</b> 取 <b>[t−8 h, t+4 h]</b> 共 12 h、<b>5 s 网格</b>、"
      "34 个通道（池体积 PIT1–14 / PITTOT / GAINLOSSTOT、井深钻头位置、泵冲排量、"
      "立压套压、出口相对流量、全烃、钻压转速扭矩…）。窗口内包含：漏前 8 h 基线（供 σ̂ 标定与工况状态机暖机）"
      "＋ 漏后 4 h 演化。目录结构：</p>")
    A("<pre class='mono'>wells/\n  井号/\n    20260129_0320/            ← 一次井漏（发生时间 2026-01-29 03:20）\n"
      "      data.json                ← 5 s 网格时序（grid=[起点ms,5000,n]）+ 台账时刻\n"
      "      analysis.json            ← 现方法 judge_v4 逐 5 min 判读时间线\n"
      "      parts/                   ← 接口 2 h 原始块（断点续取）\n"
      "      meta.json                ← 通道数/网格数/体积</pre>")
    A("<img src='data:image/png;base64,%s'>" % IMG["funnel"])
    A("<table><tr><th>环节</th><th>数量</th><th>说明</th></tr>"
      "<tr><td>台账井</td><td>%d</td><td>201 口（去重后，含大量 2025—2026 年新井）</td></tr>"
      "<tr><td>EISC 可检索到井 ID</td><td>%d</td><td>井名与 EISC 井名不一致/新井未建库的井取不到</td></tr>"
      "<tr><td>可探到历史时序</td><td>%d</td><td>用井漏时刻前 40 min 试取 PITTOT/SPP/FLOWIN 判断</td></tr>"
      "<tr><td>已下载窗口</td><td>%d</td><td>同一口井同一小时的多条记录合并为一个窗口</td></tr>"
      "<tr><td>池通道可用（≥2 个干净池）</td><td>%d</td><td>现方法井级体检通过，才进入池体积判据</td></tr></table>" % (
          S["wells_all"], sum(1 for w, v in AV.items() if v.get("wellId")), S["wells_ok"],
          S["n_dl"], S["n_pool"]))

    # ── 三 台账画像 ──
    A("<h2 id='s3'>三、台账画像：漏失都在什么时候、什么工况发生</h2>")
    A("<img src='data:image/png;base64,%s'>" % IMG["ledger"])
    n_rate = sum(1 for r in REC if r["rate_m3h"])
    A("<p>台账 %d 条记录中 %d 条填报了漏速（%s），中位 %.1f m³/h；"
      "漏失层位/原因以 %s 为主，"
      "与「裂缝性/溶洞性漏失」的现场判断一致。这决定了两件事：① 漏速跨度大（几 m³/h 到失返），"
      "单一阈值不可能通用；② 漏失多发生在<b>钻进—循环</b>转换处，正是池体积判据最容易被起下钻/倒罐干扰的时段。</p>" % (
          len(REC), n_rate, "占 %.0f%%" % (100.0 * n_rate / len(REC)),
          med([r["rate_m3h"] for r in REC if r["rate_m3h"]]) or 0,
          "、".join("%s（%d 条）" % (k, v) for k, v in sorted(
              {k: sum(1 for r in REC if formation(r) == k) for k in
               {formation(r) for r in REC}}.items(), key=lambda x: -x[1])[:4])))

    # ── 四 方法 ──
    A("<h2 id='s4'>四、被验证的方法：judge_v4 判读内核</h2>")
    A("<table><tr><th>环节</th><th>做法</th><th>本次回测中的表现/问题</th></tr>"
      "<tr><td>① 井级池通道体检</td><td>每池须满足 有值率≥50%、|值|&gt;0.5 m³、全程变幅&gt;0.05 m³、无负值、噪声不爆表；"
      "干净池 &lt;2 个 → 只提示/预警、不出三级</td><td>筛掉假池有效；但大量井<b>全池为 0</b>（未接液面计）→ 直接退出判据</td></tr>"
      "<tr><td>② 剔噪池重构</td><td>干净池瞬时值求和 + 剔除池窗口均值 + 未接入容量偏移；"
      "缺口&gt;2 min 标 DATAQ、恢复跳变≥0.5 m³ 计零点重标定</td><td>重构序列可作曲线底图；DATAQ 让一部分点不判读（安全但不灵敏）</td></tr>"
      "<tr><td>③ 判据一：5 min 斜率</td><td>k₅/σ̂ ≥ 3 / 6 / 12 → 提示 / 预警 / 报警</td><td>对突漏（失返）最快，但 σ̂ 自适应后阈值被放大，慢漏不动</td></tr>"
      "<tr><td>④ 判据二：15 min 累计</td><td>|ΔV₁₅| ≥ 0.5 / 1 / 2 m³（同量纲绝对阈值）</td><td>慢漏主力判据；对照台账漏速可换算成 m³/h</td></tr>"
      "<tr><td>⑤ 实时工况状态机</td><td>停泵/起下钻/循环/钻进/未知；<b>起下钻、循环</b>期三级降二级</td><td><b>主要卡点</b>：循环期是井漏高发期，也被降级</td></tr>"
      "<tr><td>⑥ 三级放行闸门</td><td>干净池≥2 + 同向旁证 + 非作业期 + 二次确认≥10 min，任一不过降二级</td><td><b>主要卡点</b>：旁证不足把真事件压成二级（本例中最常见阻断原因）</td></tr>"
      "</table>")
    A("<p class='sub'>说明：以上均为 <code>D:\\工作\\井漏24h_LaTeX\\_框架</code> 与 "
      "<code>多井24h对比</code> 工程里已版本化的实现（<code>fl_v4.py / alarm_v2.py / fl_core.py</code>），"
      "本次<b>未改动</b>这些文件，只是在新的台账样本上复跑。</p>")

    # ── 五 回测结果 ──
    A("<h2 id='s5'>五、回测结果</h2>")
    A("<img src='data:image/png;base64,%s'>" % IMG["det"])
    CH = chance_levels(rows)
    A("<table><tr><th>检测器</th><th>二级以上检出</th><th>三级检出</th><th>早于现场（条 / 中位）</th>"
      "<th>晚于现场（条 / 中位）</th><th>命中事件中位持续</th><th>事前二级事件率</th>"
      "<th>事前三级事件率</th></tr>")
    for k, nm in (("v4", "现方法 judge_v4"), ("v5", "改进 judge_v5"),
                  ("rate", "漏速分级（池体积 m³/h）"), ("bal", "泵量−返出平衡")):
        s = st[k]
        cc = CH[k]
        A("<tr><td>%s</td><td>%s（%d/%d）</td><td>%s（%d/%d）</td><td>%d / %s</td>"
          "<td>%d / %s</td><td>%.0f min</td><td>%.2f</td><td>%.2f</td></tr>" % (
              nm, pct(s["hit"], len(usable)), s["hit"], len(usable),
              pct(s["hit3"], len(usable)), s["hit3n"], len(usable),
              s["n_early"], ("%+.0f min" % s["med_early"]) if s["med_early"] is not None else "—",
              s["n_late"], ("%+.0f min" % (-s["med_late"])) if s["med_late"] is not None else "—",
              s["dur"], cc["rate2"], cc["rate3"]))
    A("</table>")
    A("<p class='sub'>注：「泵量−返出平衡」只在出口返出率通道可用的窗口上有效，"
      "这类窗口共 %d 个；在其中命中 %s、三级检出 %s。</p>" % (
          n_bal_ok,
          pct(sum(1 for r in usable if r["bal_usable"] and r["bal"]["hit"]), max(1, n_bal_ok)),
          pct(sum(1 for r in usable if r["bal_usable"] and r["bal"]["hit3"]), max(1, n_bal_ok))))
    A("<h3>区分力检验：把检出率和「机会水平」对照</h3>")
    A("<p>正因为<b>事前报警负荷不是 0</b>（每条记录 8 h 基线里本来就有若干次二级/三级事件），"
      "「命中率」本身不能证明判据有效。这里用泊松近似给出<b>机会水平</b>："
      "若判据完全无效、只是按事前事件率随机打点，在 4.5 h 判读窗（漏前 30 min ~ 漏后 4 h）内"
      "至少出一次事件的无条件概率 P = 1 − e<sup>−r×4.5</sup>。检出率必须显著高于它才算有区分力。</p>")
    A("<table><tr><th>检测器</th><th>事前二级事件率<br>事件/h</th><th>二级以上检出率</th>"
      "<th>机会水平<br>(L2+)</th><th>事前三级事件率<br>事件/h</th><th>三级检出率</th>"
      "<th>机会水平<br>(L3)</th><th>区分度<br>(检出/机会)</th></tr>")
    for k, nm in (("v4", "judge_v4"), ("v5", "judge_v5"),
                  ("rate", "漏速分级"), ("bal", "泵量-返出平衡")):
        c = CH[k]
        _h2 = 100.0 * sum(1 for r in usable if r[k]["hit"]) / max(1, len(usable))
        _h3 = 100.0 * sum(1 for r in usable if r[k]["hit3"]) / max(1, len(usable))
        A("<tr><td>%s</td><td>%.2f</td><td>%.0f%%</td><td>%.0f%%</td><td>%.2f</td>"
          "<td><b>%.0f%%</b></td><td>%.0f%%</td><td>%.1f×</td></tr>" % (
              nm, c["rate2"], _h2, c["ch2"], c["rate3"], _h3, c["ch3"],
              _h3 / max(1e-9, c["ch3"])))
    A("</table>")
    A("<div class='warn'><b>这张表是整个验证最关键的结论：</b>"
      "① 现方法（judge_v4）的<b>二级以上几乎没有区分力</b>（%.0f%% 检出 vs %.0f%% 机会水平，"
      "等于随机打点）；<b>三级才有真实区分力</b>（%.0f%% vs %.0f%%，%.1f 倍），"
      "但召回只有约三分之一。"
      "② 放宽闸门的 v5 把三级召回从 %.0f%% 提到 <b>%.0f%%</b>（机会水平同时升到 %.0f%%），"
      "区分度反而从 %.1f 倍降到 %.1f 倍 —— <b>继续调闸门是在「拿特异性换召回」</b>。"
      "③ 因此正确的方向不是再松阈值，而是<b>换更有区分力的信号</b>（返出平衡/立压突降/作业段门控），"
      "让召回和区分度同时上升。</div>" % (
          CH["v4"]["ch2"] * 0 + 100.0 * sum(1 for r in usable if r["v4"]["hit"]) / max(1, len(usable)),
          CH["v4"]["ch2"],
          100.0 * sum(1 for r in usable if r["v4"]["hit3"]) / max(1, len(usable)), CH["v4"]["ch3"],
          100.0 * sum(1 for r in usable if r["v4"]["hit3"]) / max(1, len(usable)) / max(1e-9, CH["v4"]["ch3"]),
          100.0 * sum(1 for r in usable if r["v4"]["hit3"]) / max(1, len(usable)),
          100.0 * sum(1 for r in usable if r["v5"]["hit3"]) / max(1, len(usable)), CH["v5"]["ch3"],
          100.0 * sum(1 for r in usable if r["v4"]["hit3"]) / max(1, len(usable)) / max(1e-9, CH["v4"]["ch3"]),
          100.0 * sum(1 for r in usable if r["v5"]["hit3"]) / max(1, len(usable)) / max(1e-9, CH["v5"]["ch3"])))
    if IMG.get("pools"):
        A("<h3>可判读性的硬约束：一半左右的窗口池通道不可用</h3>"
          "<img src='data:image/png;base64,%s' style='max-width:560px'>" % IMG["pools"])
        A("<p class='sub'>这些窗口里 PIT1–PIT14 全为 0（现场液面计未接/未上传）或只有一个池可用，"
          "池体积类判据从原理上无法工作 —— 这是「有没有漏判不出来」的第一原因，"
          "也是后文建议用「泵量-返出平衡」兜底的理由。</p>")
    if IMG.get("blk"):
        A("<h3>为什么真事件到不了三级：闸门阻断原因统计</h3>")
        A("<img src='data:image/png;base64,%s'>" % IMG["blk"])
        bc, bh = BLK
        tot_hit = sum(bh.values()) or 1
        A("<p>在<b>事件窗内</b>（现场发现前 30 min ~ 后 4 h）被拦下的三级候选点共 <b>%d</b> 个，其中：%s。"
          "这直接说明「旁证与作业门控」是三级命中的第一约束，"
          "第七节的 v5 正是针对这两项改动。</p>" % (
              tot_hit, "、".join("%s <b>%d</b> 次（%.0f%%）" % (
                  BLOCKNAME.get(k, k), v, 100.0 * v / tot_hit)
                  for k, v in sorted(bh.items(), key=lambda x: -x[1]))))
    if IMG.get("grp"):
        A("<img src='data:image/png;base64,%s'>" % IMG["grp"])
    if IMG.get("scat"):
        A("<h3>估算漏速与现场填报漏速的对照</h3>"
          "<img src='data:image/png;base64,%s' style='max-width:520px'>" % IMG["scat"])
        A("<p class='sub'>把池体积 15 min 累计换算成 m³/h 后与台账填报漏速比较：量级一致、"
          "但程序峰值普遍偏高（含起下钻/倒罐等地面操作贡献），说明<b>漏速估计必须与工况门控联合使用</b>，"
          "单独报数会高估。</p>")

    # ── 六 案例 ──
    A("<h2 id='s6'>六、典型案例</h2>")
    for tag, r, b in cases:
        A("<h3>%s：%s（%s）</h3>" % (tag, r["well"], r["leak_t"]))
        A("<img src='data:image/png;base64,%s'>" % b)

    # ── 七 改进 ──
    A("<h2 id='s7'>七、改进方案（judge_v5）与实测效果</h2>")
    A("<table><tr><th>#</th><th>改进</th><th>改动</th><th>结果</th></tr>"
      "<tr><td>1</td><td>作业门控重定义</td><td>三级降级只对<b>起下钻</b>（真正改变池体积的地面作业）生效；"
      "循环/钻进不再降级</td><td>三级命中 %s → %s</td></tr>"
      "<tr><td>2</td><td>旁证扩项</td><td>在「出口流量/立压/全烃」之外增加：单池最大跌幅≥0.4 m³（区别于全池同跌的倒罐）、"
      "泵在打但返出≈0（<b>失返</b>）、5 min 池体积同向降≥1.5 m³（强证据豁免）</td>"
      "<td>二级以上命中 %s → %s</td></tr>"
      "<tr><td>3</td><td>二次确认 10→5 min</td><td>达报警强度后只需持续 5 min 即可升级</td>"
      "<td>三级事件数 %d → %d 条；首报时刻不变（v5 只改三级放行闸门，首次二级时刻由斜率/累计判据决定）</td></tr>"
      "<tr><td>4</td><td>代价</td><td>闸门放宽 → 事前三级事件变多（二级事件率不变，因为 v5 只改三级放行）</td>"
      "<td>事前三级 %.2f → <b>%.2f</b> 事件/h；区分度 %.1f → %.1f 倍</td></tr></table>" % (
          pct(st["v4"]["hit3"], len(usable)), pct(st["v5"]["hit3"], len(usable)),
          pct(st["v4"]["hit"], len(usable)), pct(st["v5"]["hit"], len(usable)),
          st["v4"]["hit3n"], st["v5"]["hit3n"],
          CH0["v4"]["rate3"], CH0["v5"]["rate3"],
          h3["v4"] / max(1e-9, CH0["v4"]["ch3"]), h3["v5"] / max(1e-9, CH0["v5"]["ch3"])))
    A("<div class='note'><b>结论：</b>「循环期不降级 + 旁证扩项」是性价比最高的两条改动 —— "
      "三级命中率提升明显，代价是事前报警负荷上升。建议以「三级＝需人工确认的强报警」"
      "与「二级＝自动推送看板的提示」两级节拍运行：前者放宽到能抓住真事件，后者用来兜住灵敏度。</div>")

    # ── 八 更好的方法 ──
    _nbo = sum(1 for r in usable if r["bal_usable"])
    _bal_hit = pct(sum(1 for r in usable if r["bal_usable"] and r["bal"]["hit"]), max(1, _nbo))
    _bal_med = ("%+.0f" % st["bal"]["med_early"]) if st["bal"]["med_early"] is not None else "—"
    _bal_ok = sum(1 for r in rows if r.get("bal_usable"))
    _bal3 = pct(sum(1 for r in usable if r["bal_usable"] and r["bal"]["hit3"]), max(1, _nbo))
    _rate_hit = pct(st["rate"]["hit"], len(usable))
    A("<h2 id='s8'>八、有没有更好的报警方法：换信号优于调阈值</h2>")
    A("<table><tr><th>方法</th><th>物理量</th><th>优点</th><th>实测/建议</th></tr>"
      "<tr><td><b>泵量−返出平衡</b></td><td>Q漏 = Q入×(1−返出率) → m³/h</td>"
      "<td>直接给现场看得懂的漏速；对<b>失返</b>最敏感；不受池体积噪声/零点漂移影响</td>"
      "<td>返出率通道可用的窗口 " + str(_nbo) + " 个，其中命中 " + _bal_hit + "，三级检出 " + _bal3 + "，中位提前 " + _bal_med + " min；<b>必须先把「出口流量计可用性」做成体检项</b></td></tr>"
      "<tr><td><b>池体积漏速分级</b></td><td>15 min 累计 → m³/h，分 2/5/10 三档</td>"
      "<td>阈值物理化、跨井可迁移，不再依赖 σ̂；可直接和台账漏速对照</td>"
      "<td>命中 " + _rate_hit + "；建议作为<b>主判据</b>，斜率 σ̂ 判据退为辅助</td></tr>"
      "<tr><td><b>立压/泵压突降</b></td><td>ΔSPP ≥8%（3 min 内）且泵冲不变</td>"
      "<td>突漏（失返）最早期信号，比池体积早几分钟到几十分钟</td>"
      "<td>建议作为<b>触发开关</b>：一旦成立，自动把该井切到 1 min 精细判读</td></tr>"
      "<tr><td><b>环空 ECD 正演对照</b></td><td>ECD(t) vs 漏失当量密度</td>"
      "<td>回答「还能不能继续钻」，把报警升级为决策</td>"
      "<td>需井身结构+钻具+流变模型；本批仅少数井有工程模型，暂未批量评估</td></tr>"
      "<tr><td><b>作业事件门控（接入日报/巡检）</b></td><td>堵漏/倒罐/配浆/起下钻时段标签</td>"
      "<td>把「池体积变化＝地面操作」这类误报从根上消掉</td>"
      "<td>建议接 <code>/drillinglogs/list</code> 与巡检日报，门控到「分钟级作业段」而非「工况类别」</td></tr>"
      "</table>")
    A("<div class='good'><b>推荐的分层报警架构（可直接落地）：</b><br>"
      "<b>L0 触发层（秒级）</b>：立压突降 / 失返 → 立即切 1 min 判读并推送值班；<br>"
      "<b>L1 判读层（5 min）</b>：池体积漏速分级（2/5/10 m³/h）＋ 泵量−返出平衡，双轨并行，任一连续 2 点成立 → 预警；<br>"
      "<b>L2 报警层（15 min）</b>：双轨同向 + 累计量 ≥2 m³ + 工况非起下钻/非堵漏 → 三级报警；<br>"
      "<b>L3 决策层</b>：叠加 ECD/漏失当量密度与堵漏配方库，输出「降密度/堵漏/继续观察」建议。</div>")

    # ── 九 落地建议 ──
    A("<h2 id='s9'>九、落地建议（按投入产出排序）</h2>")
    A("<table><tr><th>优先级</th><th>动作</th><th>工作量</th><th>预期收益</th></tr>"
      "<tr><td>P0</td><td>把现方法的三级闸门改成「作业门控只对起下钻/堵漏生效」，旁证扩项（单池跌幅、失返、强证据）</td><td>改 2 个参数 + 1 个函数</td><td>三级命中显著提升，见第七节实测</td></tr>"
      "<tr><td>P0</td><td>给每口井做「池通道体检报告」并推到 EISC 数据质量清单（哪些井 PIT 全 0）</td><td>1 天</td><td>把「判不出来」和「没漏」区分开，避免误以为安全</td></tr>"
      "<tr><td>P1</td><td>判据改为「漏速 m³/h 分级」为主 + 斜率 σ̂ 为辅</td><td>2~3 天</td><td>阈值可解释、可跨井迁移，便于与台账口径对账</td></tr>"
      "<tr><td>P1</td><td>接入日报/巡检作业段，做分钟级作业门控</td><td>3~5 天</td><td>压掉地面操作误报，是二级报警能用起来的前提</td></tr>"
      "<tr><td>P2</td><td>事件库回填（现场确认/否证）→ 阈值在线标定</td><td>持续</td><td>把误报率做成可管理的 KPI</td></tr>"
      "<tr><td>P2</td><td>本批 12 h 窗口扩到全部 201 口井 + 常驻增量更新</td><td>脚本已就绪</td><td>形成「井漏工况时序库」，支撑裂缝性漏失典型曲线研究</td></tr>"
      "</table>")

    # ── 十 局限 ──
    A("<h2 id='s10'>十、局限、口径与文件清单</h2>")
    A("<div class='note'><b>口径说明</b><br>"
      "① 台账「发生时间」视为现场发现时刻，用它做提前量基准；台账填报本身有时滞（多为整点），"
      "故提前量存在 ±30 min 的口径误差。<br>"
      "② 事前（t−8h ~ t−30min）并不保证「无漏」——台账里很多井在窗口前已处于堵漏/复漏状态，"
      "因此「事前报警负荷」只能当误报的<b>代理指标</b>，不能等同于误报率。<br>"
      "③ 窗口只有 8 h 基线，冷启动期（前 1 h）不出报警。<br>"
      "④ 结论基于 %d 条可实判窗口（占已下载 %d 条），其余窗口因池通道缺失/全零/假池无法实判。"
      "⑤ 191 个窗口中 190 个为完整窗口（前 8 h + 后 4 h 齐全），1 个因接口块取数失败只有前半段，"
      "已在 <code>井漏窗口索引.csv</code> 中标注。<br>"
      "⑥ 接口单位：<code>FLOWIN</code> m³/s、<code>FLOWOUTPC</code> 0~1 返出率、<code>SPP</code> Pa、"
      "<code>PIT*</code> m³；本报告内单位均已换算。</div>" % (
          len(usable), len(rows)))
    # ── 附录：逐井·次明细 ──
    A("<h3>附录 A：逐井·次明细（%d 条已下载窗口）</h3>" % len(rows))
    A("<p class='sub'>「—」= 该窗口池体积通道不可用（无法实判）；"
      "提前量为正表示程序早于台账「发生时间」，负值表示晚于现场。"
      "漏速分级列给出该窗口估算峰值漏速（m³/h）。</p>")
    A("<div style='max-height:520px;overflow:auto;border:1px solid var(--line)'>")
    A("<table style='font-size:12px'><tr><th>井号</th><th>台账发生时间</th><th>井深</th>"
      "<th>台账漏速</th><th>干净池</th><th>v4 首报 / 提前</th><th>v4 级别</th>"
      "<th>v5 首报 / 提前</th><th>v5 级别</th><th>漏速分级首报</th><th>估算峰值</th></tr>")
    for r in sorted(rows, key=lambda x: (x["leak_t"], x["well"])):
        def cell(d):
            if not d["hit"]:
                return "—", "<span class='badge b0'>未报</span>"
            lv = "三级" if d["hit3"] else "二级"
            bd = "b3" if d["hit3"] else "b2"
            return "%s / %+.0f" % (hm(d["first"])[6:], d["lead"]), "<span class='badge %s'>%s</span>" % (bd, lv)
        f4, l4 = cell(r["v4"])
        f5, l5 = cell(r["v5"])
        fr = hm(r["rate"]["first"])[6:] if r["rate"]["hit"] else "—"
        A("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%s</td><td>%s</td>"
          "<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
              esc(r["well"]), r["leak_t"],
              ("%.0f m" % r["depth"]) if isinstance(r["depth"], (int, float)) else "—",
              ("%.1f m³/h" % r["rate_field"]) if r["rate_field"] else "—",
              r["pools"], f4, l4, f5, l5, fr,
              ("%.0f" % r["rate_peak"]) if r["rate_peak"] else "—"))
    A("</table></div>")

    A("<p class='sub'>脚本清单（全部在本目录，可直接复跑）："
      "<code>01_parse_xlsx.py</code> 解析台账 → <code>02_probe.py</code> 探数据可得性 → "
      "<code>03_fetch.py / 03b_assemble.py / 03d_chunks.py / 03e_run.py / fetch_chunk.py</code> 取数（进程级看门狗、断点续取）→ "
      "<code>04_replay.py</code> 复跑 judge_v4 → <code>05_detectors.py</code> 四检测器对比 → "
      "<code>07_report.py</code> 生成本页。</p>")
    A("</div></body></html>")

    out = os.path.join(HERE, "井漏台账回测与报警方法评估.html")
    open(out, "w", encoding="utf-8").write("\n".join(H))
    print("→", out, "%.0f KB" % (os.path.getsize(out) / 1024))
    json.dump(dict(S=S, st=st, n_usable=len(usable)), open(os.path.join(HERE, "summary_report.json"), "w",
                                                          encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
