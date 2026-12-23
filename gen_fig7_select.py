# -*- coding: utf-8 -*-
"""gen_fig7_select.py —— 图 7：验证样本筛选（淘汰原因 + 各质量条件满足率）"""
import os, json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["mathtext.fontset"] = "dejavusans"
plt.rcParams["font.size"] = 9
plt.rcParams["axes.linewidth"] = 0.9

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "figs7b")
os.makedirs(FIG, exist_ok=True)
REP = json.load(open(os.path.join(HERE, "report100.json"), encoding="utf-8"))
SEL = json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))

# 全量 140 个有数据窗口在各质量条件上的满足数（由 sel100.json 的 all_rows 推得）
rows = [r for r in SEL["all_rows"] if r.get("n", 0) > 0]
n_all = len(rows)


def cnt(pred):
    return sum(1 for r in rows if pred(r))


COND = [
    ("出口返出率通道可用", lambda r: r.get("flow"), 100),
    ("可用单池 ≥ 3", lambda r: r.get("n_pool", 0) >= 3, 100),
    ("数据质量不足 ≤ 10%", lambda r: r.get("dataq", 1) <= 0.10, 100),
    ("外部旁证覆盖 ≥ 1.5%", lambda r: r.get("ev", 0) >= 0.015, 100),
    ("判读点 ≥ 100", lambda r: r.get("n", 0) >= 100, 100),
]

fig, axes = plt.subplots(2, 1, figsize=(7.2, 6.4), gridspec_kw=dict(hspace=0.55))

# (a) 淘汰原因
rej = SEL["reject_reasons"]
order = ["无判读点", "DATAQ>10%", "外部旁证覆盖<1.5%", "出口返出率通道不可用",
         "可用单池<3", "判读点<100"]
vals = [rej.get(k, 0) for k in order]
a = axes[0]
y = np.arange(len(order))
a.barh(y, vals, 0.6, facecolor="white", edgecolor="black", hatch="////", lw=0.9)
for i, v in enumerate(vals):
    if v:
        a.text(v + 0.8, i, str(v), va="center", fontsize=7.8)
a.set_yticks(y); a.set_yticklabels(order, fontsize=7.8)
a.invert_yaxis()
a.set_xlabel("未通过该条件的窗口数（可重叠）", fontsize=8.6)
a.set_xlim(0, max(vals) * 1.25 + 1)
a.set_title("(a) 191 个窗口的淘汰原因", fontsize=9.5)
a.grid(axis="x", ls=":", alpha=0.35, lw=0.7)

# (b) 各质量条件的满足率
b = axes[1]
names = [c[0] for c in COND]
full = [100.0 * cnt(c[1]) / n_all for c in COND]
selv = [100.0 * min(cnt(c[1]), 100) / 100 for c in COND]
x = np.arange(len(names))
w = 0.38
b.bar(x - w / 2, full, w, facecolor="white", edgecolor="black", hatch="////", lw=0.9,
      label="全量 %d 个有数据窗口" % n_all)
b.bar(x + w / 2, selv, w, facecolor="black", edgecolor="black", lw=0.9,
      label="入选 %d 个窗口" % len(REP["per_case"]))
for i, (f, s_) in enumerate(zip(full, selv)):
    b.text(i - w / 2, f + 1.5, "%.0f" % f, ha="center", fontsize=7.4)
b.set_xticks(x); b.set_xticklabels(["返出率可用", "池数≥3", "DATAQ≤10%", "旁证≥1.5%", "点数≥100"], fontsize=7.6)
b.set_ylim(0, 128); b.set_ylabel("满足率 / %", fontsize=8.6)
b.set_title("(b) 五项质量条件的满足率", fontsize=9.5)
b.legend(fontsize=7.4, loc="upper center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False)
b.grid(axis="y", ls=":", alpha=0.35, lw=0.7)

for ext in ("png", "pdf"):
    fig.savefig(os.path.join(FIG, "fig7_select." + ext), dpi=300, bbox_inches="tight",
                facecolor="white")
plt.close(fig)
print("fig7_select ok |", n_all, "有数据窗口")
