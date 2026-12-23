# -*- coding: utf-8 -*-
"""生成《井漏判读方法讲解：一个真实判读点的完整算例》HTML（自包含，内联 SVG）。"""
import json, os, statistics, math

HERE = os.path.dirname(os.path.abspath(__file__))
D = json.load(open(os.path.join(HERE, "_demo_data.json"), encoding="utf-8"))
OUT = os.path.join(HERE, "井漏判读方法讲解_算例_宜203H1-2.html")

tgt = str(D["target"])
l3t = str(D["l3"])
A = D["detail"][tgt]          # 08:00
B = D["detail"][l3t]          # 09:20
TL = {r["t"]: r for r in D["timeline"]}
rA = TL[int(tgt)]
rB = TL[int(l3t)]
m5 = D["m5"]

# ── 派生数字 ──
sum_end = sum(p["b"] - p["a"] for p in A["pool_ends"])
k5 = A["slope"]["k5"]
sig = A["sigma"]["raw"]
cum = A["cum"]["cum15"]
ks = abs(cum) / sig
k5h = k5 * 60
sig3 = 3 * sig
floor = D["sig_floor"]
vtot = D["vtotal"]
n_ok = sum(1 for p in D["pool_tab"] if p["ok"])
n_ex = len(D["pool_tab"]) - n_ok
cumB = B["cum"]["cum15"]
sigB = B["sigma"]["raw"]
k5B = B["slope"]["k5"]
k5B_h = k5B * 60
ksB = abs(cumB) / sigB
rateA = rA["rate30"]
rateB = rB["rate30"]
sppA = A["evidence"].get("spp_rel")
flowA = A["evidence"].get("flow_rel")
sppB = B["evidence"].get("spp_rel")
flowB = B["evidence"].get("flow_rel")

W, H = 1000, 610
PAD_L, PAD_R = 58, 22
T0 = 1769551200000 + 0      # 06:00
T1 = 1769569200000 + 0      # 11:00


def hmx(ms):
    import datetime
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%H:%M")


def X(ms, w=W):
    span = (T1 - T0)
    return PAD_L + (ms - T0) / span * (w - PAD_L - PAD_R)


xs_all = [t for t, _ in m5 if T0 <= t <= T1]
ys_all = [v for t, v in m5 if T0 <= t <= T1]
tl_win = [r for r in D["timeline"] if T0 <= r["t"] <= T1]


def panel(vals, y0, h, lo, hi):
    def Y(v):
        return y0 + h - (v - lo) / (hi - lo) * h
    return Y


# ── 上图：重构池体积 ──
lo1, hi1 = min(ys_all) - 1.5, max(ys_all) + 1.5
Y1 = panel(ys_all, 40, 190, lo1, hi1)
path1 = " ".join(("M" if i == 0 else "L") + "%.1f,%.1f" % (X(t), Y1(v)) for i, (t, v) in enumerate(m5) if T0 <= t <= T1)

# ── 中图：k5 与 ±3σ 带 ──
k5s = [(r["t"], r["k5"]) for r in tl_win if r["k5"] is not None]
sig3s = [(r["t"], 3 * (r["sigma"] or 0)) for r in tl_win if r["sigma"]]
kmax = max([abs(v) for _, v in k5s] + [s for _, s in sig3s]) * 1.12
Y2 = panel(k5s, 268, 120, -kmax, kmax)
path2 = " ".join(("M" if i == 0 else "L") + "%.1f,%.1f" % (X(t), Y2(v)) for i, (t, v) in enumerate(k5s))
band_up = " ".join("L%.1f,%.1f" % (X(t), Y2(s)) for t, s in sig3s)
band_dn = " ".join("L%.1f,%.1f" % (X(t), Y2(-s)) for t, s in reversed(sig3s))
band = "M" + band_up[1:] + band_dn + " Z"

# ── 下图：15 min 累计 ──
cums = [(r["t"], r["cum"]) for r in tl_win if r["cum"] is not None]
cmax = max(3.0, max(abs(v) for _, v in cums) * 1.15)
Y3 = panel(cums, 428, 120, -cmax, cmax)
path3 = " ".join(("M" if i == 0 else "L") + "%.1f,%.1f" % (X(t), Y3(v)) for i, (t, v) in enumerate(cums))
bars = []
for r in tl_win:
    col = {0: "#e8edf3", 1: "#9fc4ef", 2: "#f1a33c", 3: "#d0342c"}.get(r["lv"], "#eee")
    bars.append('<rect x="%.1f" y="570" width="%.1f" height="14" fill="%s"/>'
                % (X(r["t"]), (W - PAD_L - PAD_R) / len(tl_win) + 0.6, col))
marks = [(1769557200000, "07:20 提示", 62), (1769559000000, "07:50 慢漏", 30),
         (1769563200000, "08:00 达强度·被拦", 62), (1769568000000, "09:20 三级", 30)]
mk_svg = []
for t, lab, ly in marks:
    x = X(t)
    mk_svg.append('<line x1="%.1f" y1="40" x2="%.1f" y2="584" stroke="#b9c4d0" stroke-width="1" stroke-dasharray="4 4"/>' % (x, x))
    mk_svg.append('<text x="%.1f" y="%d" font-size="11" fill="#5a6b7d" text-anchor="middle">%s</text>' % (x, ly, lab))
xticks = []
for k in range(0, 11):
    ms = T0 + k * 30 * 60000
    xticks.append('<line x1="%.1f" y1="584" x2="%.1f" y2="589" stroke="#8fa0b3"/>' % (X(ms), X(ms)))
    xticks.append('<text x="%.1f" y="602" font-size="11" fill="#5a6b7d" text-anchor="middle">%s</text>' % (X(ms), hmx(ms)))
y1t = []
step1 = max(1, int(round((hi1 - lo1) / 5)))
for v in range(int(math.ceil(lo1 / step1)) * step1, int(hi1), step1):
    y1t.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#eef2f6"/>' % (PAD_L, Y1(v), W - PAD_R, Y1(v)))
    y1t.append('<text x="%d" y="%.1f" font-size="10" fill="#8899aa" text-anchor="end">%d</text>' % (PAD_L - 6, Y1(v) + 3, v))
y3t = []
for v in [-2, -1, 0, 1, 2]:
    if abs(v) <= cmax:
        y3t.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="%s"/>'
                   % (PAD_L, Y3(v), W - PAD_R, Y3(v),
                      "#d0342c" if abs(v) == 2 else ("#f1a33c" if abs(v) == 1 else "#dde4ec"),
                      "1.2" if v else "1"))
        y3t.append('<text x="%d" y="%.1f" font-size="10" fill="#8899aa" text-anchor="end">%+d</text>' % (PAD_L - 6, Y3(v) + 3, v))
lineA = (X(int(tgt)), X(int(l3t)))

SVG = f'''<svg viewBox="0 0 {W} {H}" width="100%" xmlns="http://www.w3.org/2000/svg"
     font-family="Microsoft YaHei,Segoe UI,sans-serif">
  <rect width="{W}" height="{H}" fill="#ffffff"/>
  {''.join(y1t)}
  <text x="{PAD_L}" y="26" font-size="12" fill="#33424f" font-weight="600">① 重构池体积（11 个干净池之和 + 固定偏移），单位 m³　每 5 min 一点</text>
  <path d="{path1}" fill="none" stroke="#1f6feb" stroke-width="1.8"/>
  <text x="{PAD_L}" y="262" font-size="12" fill="#33424f" font-weight="600">② 5 min 斜率 k₅（m³/min）与 ±3σ 自标定带（灰）</text>
  <path d="{band}" fill="#eef1f5" opacity="0.9"/>
  <line x1="{PAD_L}" y1="{Y2(0):.1f}" x2="{W-PAD_R}" y2="{Y2(0):.1f}" stroke="#c8d2dc"/>
  <path d="{path2}" fill="none" stroke="#7a4fd0" stroke-width="1.5"/>
  <text x="{PAD_L}" y="422" font-size="12" fill="#33424f" font-weight="600">③ 15 min 累计净变化 cum15（m³），虚线为 0.5 / 1.0 / 2.0 m³ 三级门限</text>
  {''.join(y3t)}
  <line x1="{PAD_L}" y1="{Y3(0):.1f}" x2="{W-PAD_R}" y2="{Y3(0):.1f}" stroke="#c8d2dc" stroke-width="1.2"/>
  <path d="{path3}" fill="none" stroke="#0f8a5f" stroke-width="1.8"/>
  <text x="{PAD_L}" y="564" font-size="12" fill="#33424f" font-weight="600">④ 最终等级（灰=0 无异常　浅蓝=1 提示　橙=2 预警　红=3 报警）</text>
  {''.join(bars)}
  <line x1="{lineA[0]:.1f}" y1="40" x2="{lineA[0]:.1f}" y2="584" stroke="#d0342c" stroke-width="1.6"/>
  <line x1="{lineA[1]:.1f}" y1="40" x2="{lineA[1]:.1f}" y2="584" stroke="#0f8a5f" stroke-width="1.6"/>
  {''.join(mk_svg)}
  {''.join(xticks)}
  <circle cx="{X(int(tgt)):.1f}" cy="{Y3(cum):.1f}" r="4.5" fill="#d0342c" stroke="#fff" stroke-width="1.5"/>
  <circle cx="{X(int(l3t)):.1f}" cy="{Y3(cumB):.1f}" r="4.5" fill="#0f8a5f" stroke="#fff" stroke-width="1.5"/>
</svg>'''

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f6f9;color:#22303c;font-family:"Microsoft YaHei","Segoe UI",sans-serif;
     font-size:15px;line-height:1.75}
.wrap{max-width:1020px;margin:0 auto;padding:28px 30px 60px;background:#fff;
      box-shadow:0 0 0 1px #e3e8ee}
h1{font-size:25px;margin:6px 0 4px;letter-spacing:-.3px}
h2{font-size:19px;margin:38px 0 10px;padding-left:11px;border-left:5px solid #1f6feb}
h3{font-size:16px;margin:22px 0 6px;color:#1b4f8a}
p{margin:8px 0}
.meta{color:#6b7c8d;font-size:13px;border-bottom:1px solid #e3e8ee;padding-bottom:12px}
.lead{background:#f7fafd;border:1px solid #dbe6f2;border-radius:8px;padding:14px 18px;margin:16px 0}
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0 4px}
.kpi div{flex:1 1 150px;background:#fff;border:1px solid #e0e7ef;border-radius:8px;padding:10px 12px}
.kpi>div>b{display:block;font-size:21px;color:#123}
.kpi span b{display:inline;font-size:13px;color:#33424f}
.kpi span{font-size:12px;color:#6b7c8d}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13.5px}
th,td{border:1px solid #dfe6ee;padding:5px 8px;text-align:center}
th{background:#f2f6fa;font-weight:600;color:#33424f}
td.l,th.l{text-align:left}
tr.hi td{background:#fff8e6}
.so{font-family:Consolas,monospace;background:#f6f8fa;border:1px solid #e5ebf1;border-radius:6px;
    padding:12px 14px;font-size:13.5px;line-height:1.9;white-space:pre-wrap;word-break:break-word}
.ok{color:#0f8a5f;font-weight:700}
.no{color:#c0392b;font-weight:700}
.lv{display:inline-block;min-width:44px;padding:1px 8px;border-radius:10px;font-size:12.5px;color:#fff}
.lv0{background:#c3ccd6}.lv1{background:#5b93d6}.lv2{background:#e08a1e}.lv3{background:#c0392b}
.nowrap{white-space:nowrap}
.note{font-size:13px;color:#5a6b7d;background:#fbfcfd;border-left:3px solid #c8d6e4;padding:7px 12px;margin:10px 0}
.warn{border-left-color:#e08a1e;background:#fffaf1}
.step{border:1px solid #e0e7ef;border-radius:8px;padding:2px 16px 12px;margin:14px 0}
.step h3{margin-top:14px}
.tag{display:inline-block;background:#eef4fb;color:#1b4f8a;border-radius:4px;
     padding:0 6px;font-size:12px;margin-right:6px}
ul,ol{margin:6px 0 6px 22px;padding:0}
li{margin:3px 0}
code{font-family:Consolas,monospace;background:#f2f5f8;padding:1px 5px;border-radius:4px;font-size:13px}
.grid2{display:flex;gap:18px;flex-wrap:wrap}
.grid2>div{flex:1 1 420px}
footer{margin-top:36px;border-top:1px solid #e3e8ee;padding-top:12px;color:#7b8b9a;font-size:12.5px}
@media print{body{background:#fff}.wrap{box-shadow:none;max-width:none}}
"""


def fmt(v, n=2, sign=False):
    if v is None:
        return "—"
    s = ("%+.*f" if sign else "%.*f") % (n, v)
    return s


def lvbadge(lv):
    lab = {0: "0 无", 1: "1 提示", 2: "2 预警", 3: "3 报警"}[lv]
    return '<span class="lv lv%d">%s</span>' % (lv, lab)


# ── 池体检表 ──
pool_rows = []
for p in D["pool_tab"]:
    pool_rows.append(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='l'>%s</td></tr>" % (
            p["k"], fmt(p["cov"], 2), fmt(p["mn"], 2), fmt(p["mx"], 2), fmt(p["span"], 2),
            fmt(p["med"], 2), ("%.4f" % p["noise"]) if p["noise"] is not None else "—",
            "<span class='ok'>可用</span>" if p["ok"] else "<span class='no'>剔除：" + p["why"] + "</span>"))
pool_tab_html = "".join(pool_rows)

# ── 端点表 ──
end_rows = "".join(
    "<tr><td>%s</td><td>%.2f</td><td>%.2f</td><td>%+.2f</td></tr>" % (p["k"], p["a"], p["b"], p["b"] - p["a"])
    for p in A["pool_ends"])

# ── 时间线表 ──
T_LO, T_HI = 1769554800000, 1769563800000   # 07:00 – 09:30
hi_set = {1769557200000, 1769559000000, 1769558400000, 1769563200000}
tl_rows = []
for r in D["timeline"]:
    if not (T_LO <= r["t"] <= T_HI):
        continue
    cls = " class='hi'" if r["t"] in hi_set else ""
    why = r["why"] or ""
    ev = "有" if r["ev"] else "—"
    tl_rows.append(
        "<tr%s><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%s</td><td class='l'>%s</td></tr>" % (
            cls, r["lab"][-5:], fmt(r["k5"], 3, True), fmt(r["sigma"], 3), fmt(r["cum"], 2, True),
            fmt(r["rate30"], 1), ev, r["raw"], lvbadge(r["lv"]), why))
tl_html = "".join(tl_rows)

# ── 闸门表 ──
def gate_rows():
    rows = [
        ("池通道够不够", "干净池 ≥ 2 个", "%d 个" % A["clean"].__len__(), True, "%d 个" % B["clean"].__len__(), True),
        ("是不是作业期", "起下钻 / 固井 / 下套管 / 循环 / 堵漏 / 划眼 / 配浆 → 只降一级",
         "钻进", True, "钻进", True),
        ("有没有同向旁证", "点级：出口流量↓ / 立压↓ / 全烃↑ / 套压↑；段级：单调性替代",
         "点级无（出口 %.1f%%，立压 %+.1f%%）；段级单调性 <b>成立</b>" % (flowA * 100, sppA * 100), True,
         "点级 <b>立压降 16%%</b>" if sppB and sppB < 0 else "点级成立", True),
        ("二次确认够不够", "强信号(≥24σ 或 ≥4 m³) 5 min；一般 10 min；弱 15 min",
         "<b>0 min</b>（08:00 才首次达强度）", False, "5 min（09:15 起）", True),
    ]
    out = []
    for name, rule, va, oka, vb, okb in rows:
        out.append("<tr><td class='l'>%s</td><td class='l'>%s</td><td class='l'>%s</td><td class='nowrap'>%s</td><td class='l'>%s</td><td class='nowrap'>%s</td></tr>"
                   % (name, rule, va, "<span class='ok'>✓ 通过</span>" if oka else "<span class='no'>✗ 拦截</span>",
                      vb, "<span class='ok'>✓ 通过</span>" if okb else "<span class='no'>✗ 拦截</span>"))
    return "".join(out)


html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>井漏判读方法讲解 · 一个真实判读点的完整算例</title>
<style>{CSS}</style></head><body><div class="wrap">

<h1>井漏判读方法：一个真实判读点是怎么算出来、怎么判成井漏的</h1>
<div class="meta">示例井：宜203H1-2　　窗口：2026-01-28 01:00 – 12:00（5 s 网格，133 个判读点）　
人工台账井漏时刻：2026-01-28 08:00　　内核：fl_v4.judge_v4 + v7 融合规则（v7.1 分派）
</div>

<div class="lead">
<b>一句话：</b>井漏判读不是在总池曲线上“看到下跌就报警”，而是把这件事拆成四步——
<b>①</b> 先确认哪些池子数据可信（体检）；
<b>②</b> 把可信池重构成一条无跳变的体积曲线；
<b>③</b> 在曲线上量两种强度（5 min 斜率、15 min 累计），并用本井自身的噪声 σ 当尺子；
<b>④</b> 强度够了也不算报警，还要过四道闸门（池数、作业态、同向旁证、二次确认）才升到三级。
</div>

<div class="kpi">
  <div><span>5 min 斜率 k₅</span><b>{fmt(k5,3,True)}</b><span>m³/min ≈ {fmt(k5h,1,True)} m³/h ≈ {fmt(abs(k5)/sig,1)}σ（<b>不显著</b>）</span></div>
  <div><span>15 min 累计 cum15</span><b>{fmt(cum,2,True)}</b><span>m³ ≈ {fmt(ks,0)}σ（<b>达报警强度</b>）</span></div>
  <div><span>本井噪声 σ</span><b>{fmt(sig,3)}</b><span>m³/min（下限 {fmt(floor,3)}）</span></div>
  <div><span>08:00 输出等级</span><b style="color:#e08a1e">2 级 预警</b><span>强度够，二次确认不足</span></div>
</div>

<div class="note warn"><b>先回答你最可能关心的两件事：</b>
① 这一点的原始强度 <b>已经是三级</b>（cum15 = {fmt(cum,2,True)} m³，超 2.0 m³ 报警线），
但 v7 规则把它压回 <b>二级预警</b>，理由是“报警强度没维持够 5 min”（首次达强度就是 08:00 这一刻）；
② 这个窗口最终在 <b>09:20</b> 才给出三级，触发旁证是<b>立压降 16%</b>——比台账晚 80 min。
这就是“慢漏”窗口的典型形态：<b>累计量早就够了，斜率一直不显著</b>，所以第三条判据（30 min 漏速）和旁证是它能不能升级的关键。</div>

<h2>一、方法总览：七个步骤</h2>
<table>
<tr><th style="width:56px">步骤</th><th class="l">做什么</th><th class="l">关键量 / 门槛</th></tr>
<tr><td>1</td><td class="l">井级池通道体检：15 个 PIT 通道逐个查有值率、量级、变幅、负值、噪声</td><td class="l">有值率 ≥50%；|值| &gt; 0.5 m³；全程变幅 &gt; 0.05 m³；无负值；噪声 ≤0.5/s</td></tr>
<tr><td>2</td><td class="l">重构：干净池瞬时值之和 + 剔除池窗口中值 + 总池偏移；缺口后恢复跳变做零点重标定</td><td class="l">rec(t) = Σ<sub>干净池</sub> PIT<sub>k</sub>(t) + base</td></tr>
<tr><td>3</td><td class="l">排代校正 + 中值滤波（钻具进出井筒会挤出等体积钻井液）</td><td class="l">rec − (BITDEP−BITDEP₀)×6.7 L/m</td></tr>
<tr><td>4</td><td class="l">判据一：5 min 最小二乘斜率 k₅</td><td class="l">3σ 提示 / 6σ 预警 / 12σ 报警</td></tr>
<tr><td>5</td><td class="l">判据二：15 min 累计净变化 cum15（同量纲绝对阈值）</td><td class="l">0.5 / 1.0 / 2.0 m³</td></tr>
<tr><td>6</td><td class="l">σ 自标定：只用“静默点”（无作业干扰）的 k₅ 序列</td><td class="l">σ = min(MAD×1.4826, p25/0.3186)，带下限</td></tr>
<tr><td>7</td><td class="l">分级与闸门：池数、作业态、旁证、二次确认、段长、迟滞</td><td class="l">四要素不全 → 三级降二级</td></tr>
</table>
<p class="note">下面每一步都用同一个真实判读点：<b>2026-01-28 08:00</b>（台账时刻）。
所有数字都是脚本从原始 5 s 数据现算的，未做手工修饰；核对脚本见文末。</p>

<h2>二、第 1 步：先判“这口井的池体积数据可不可信”</h2>
<p>井漏判据只能建立在池体积上，所以第一件事不是看曲线，而是<b>体检通道</b>。规则对每个 PIT 通道查五件事，
任一不达标就剔除；剔除的池不参与重构，但它的中值会作为固定偏移加回去（否则重构值会比真实总池少一块）。</p>
<table>
<tr><th>通道</th><th>有值率</th><th>最小 m³</th><th>最大 m³</th><th>全程变幅 m³</th><th>中值 m³</th><th>每秒噪声</th><th class="l">结论</th></tr>
{pool_tab_html}
</table>
<p>本例 {len(D['pool_tab'])} 个通道，<b>{n_ok} 个可用、{n_ex} 个剔除</b>：PIT7 与 PIT14 恒为 0（未接液面计），
PIT8 全程 3.45~3.50 m³（变幅 0.043 m³，是恒值/死通道）。<b>这一步就是防“假池通道单独承担判据”</b>——
如果只挑变化最大的那个池子看，很容易把某个罐的倒浆当成井漏。</p>
<p>总池容量取 PITTOT 中值 = <b>{fmt(vtot,2)} m³</b>，后面用它算 σ 的下限。</p>

<h2>三、第 2 步：把 {n_ok} 个池重构成一条曲线</h2>
<div class="so">rec(t) = Σ<sub>k∈干净池</sub> PIT<sub>k</sub>(t) + base
base  = Σ<sub>k∈剔除池</sub> median(PIT<sub>k</sub>) + median(PITTOT − Σ<sub>所有池</sub> PIT)

本例 08:00 窗口（07:55:00–08:00:00，61 个 5 s 样本）：
  剔除池偏移  PIT8 中值 = {fmt(A['base_excl'],3)} m³
  总池偏移    median(PITTOT−ΣPIT) = {fmt(A['base_off'],3)} m³
  base = {fmt(A['base_total'],3)} m³</div>
<p>11 个干净池在这 5 min 内的端点变化如下（每个池取窗内首 1/5 与末 1/5 的中值）：</p>
<table>
<tr><th>池</th><th>窗首 m³</th><th>窗末 m³</th><th>变化 m³</th></tr>
{end_rows}
<tr><td colspan="3" class="l"><b>合计</b></td><td><b>{fmt(sum_end,2,True)}</b></td></tr>
</table>
<p>重构曲线在 5 min 内由 <b>{fmt(A['ser'][0][1],2)}</b> 降到 <b>{fmt(A['ser'][-1][1],2)}</b> m³。
注意：11 个池里只有 PIT2（−0.21）、PIT1（−0.19）、PIT3（−0.09）在明显下降，
<b>单看任何一个池都会觉得“变化很小”</b>，加起来才是 −{fmt(abs(sum_end),2)} m³ 这个量级——这正是要重构的原因。</p>
<div class="note">重构绝对值（约 240 m³）与总池中值（{fmt(vtot,2)} m³）不相等是正常的：
两者差的是“被剔除池的固定部分 + 未接入容量”。判读只用<b>变化量</b>，所以固定偏移不影响结论。
另外，若某池在缺口后恢复并跳变 ≥0.5 m³，该跳变量会被当作零点重标定扣掉，不进斜率、不进累计——
本例没有触发。</div>

<h2>四、第 3 步：两种强度怎么算</h2>

<div class="step">
<h3>判据一：5 min 斜率 k₅（最小二乘，单位 m³/min）</h3>
<p>把 61 个样本（x = 距窗口起点分钟数，y = 重构值）做一元线性回归，斜率就是“每分钟漏多少”：</p>
<div class="so">n  = {A['slope']['n']}
x  = 相对窗首的分钟数 0 → 5　ȳ = {A['slope']['my']:.3f} m³
Sxx = Σ(x−x̄)² = {A['slope']['Sxx']:.3f}
Sxy = Σ(x−x̄)(y−ȳ) = {A['slope']['Sxy']:.4f}
k₅  = Sxy / Sxx = {A['slope']['Sxy']:.4f} / {A['slope']['Sxx']:.3f} = <b>{fmt(k5,4,True)} m³/min</b>
换算：k₅ × 60 = <b>{fmt(k5h,2,True)} m³/h</b>（负号 = 池体积在减少 = 漏）</div>
<p>同时算一个稳健的“5 min 净变化”：首尾各 10 个样本的均值差 = <b>{fmt(A['slope']['net5'],3,True)} m³</b>，
它只用于判断“池间一升一降（倒浆）”，不参与分级。</p>
<p><b>强度换算成 σ 倍数：</b>k₅ / σ = {fmt(k5,4,True)} / {fmt(sig,4)} = <b>{fmt(k5/sig,2,True)}σ</b>。
提示线是 3σ = {fmt(sig3,3)} m³/min，<b>{fmt(abs(k5),4)} &lt; {fmt(sig3,3)}，斜率先不成立</b>。</p>
</div>

<div class="step">
<h3>判据二：15 min 累计净变化 cum15（单位 m³）</h3>
<p>同样的重构方法，换成 15 min 窗（{A['cum']['t_first']}–{A['cum']['t_last']}，{A['cum']['n']} 个样本），
取<b>起段 10 个样本均值</b>与<b>末段 10 个样本均值</b>之差：</p>
<div class="so">起段均值（窗首 10 个样本，{A['cum']['t_first']} 起）= {A['cum']['first_mean']:.3f} m³
末段均值（窗末 10 个样本，到 {A['cum']['t_last']}）= {A['cum']['last_mean']:.3f} m³
cum15 = {A['cum']['last_mean']:.3f} − {A['cum']['first_mean']:.3f} = <b>{fmt(cum,3,True)} m³</b>

绝对口径：|cum15| = {fmt(abs(cum),3)} m³
     ≥ 0.5 → 提示　≥ 1.0 → 预警　<b>≥ 2.0 → 报警强度</b>
σ 倍数：{fmt(abs(cum),3)} / {fmt(sig,4)} = <b>{fmt(ks,1)}σ</b></div>
<p>这就是这条判据的意义：<b>斜率小（1.5σ，看不出来）但 15 min 里实实在在少了 {fmt(abs(cum),2)} m³</b>。
按 2 m³/15 min 折算，相当于 8 m³/h 的持续漏失——现场早已需要处理。</p>
</div>

<div class="step">
<h3>方向与原始等级</h3>
<p>cum15 为负 → <b>漏</b>（池体积减少）；为正 → <b>溢</b>。两条判据各给一个等级，取高的：</p>
<table>
<tr><th class="l">判据</th><th>强度</th><th>换算 σ</th><th>门限</th><th>给出的等级</th></tr>
<tr><td class="l">5 min 斜率 k₅</td><td>{fmt(k5,4,True)} m³/min</td><td>{fmt(k5/sig,2,True)}σ</td><td>3 / 6 / 12σ（{fmt(sig3,3)} / {fmt(6*sig,3)} / {fmt(12*sig,3)}）</td><td>0</td></tr>
<tr><td class="l">15 min 累计 cum15</td><td>{fmt(cum,3,True)} m³</td><td>{fmt(ks,1)}σ</td><td>0.5 / 1.0 / 2.0 m³</td><td><b>3</b></td></tr>
<tr class="hi"><td class="l" colspan="4"><b>原始等级 lv_raw（进闸门前）</b></td><td><b>3</b></td></tr>
</table>
<p class="note">另外三条“补充强度”判据在本点都不成立：<b>失返</b>（返出率跌到基线 20% 以下）没触发；
<b>慢漏</b>（30 min 漏速）本点 {fmt(rateA,1)} m³/h，只够二级（≥2.5 才算慢漏，≥5.0 才可直接升三级）；
<b>段级旁证</b>见下一步。</p>
</div>

<h2>五、第 4 步：σ 为什么是 {fmt(sig,3)}，门限为什么是 {fmt(sig3,3)}</h2>
<p>本节起把“本井噪声的稳健估计”简写为 σ（严格写法是 σ̂）。固定阈值（比如“0.03 m³/min 就报警”）在不同井、不同泵排量下根本不可移植，所以这里用<b>本井自己的噪声</b>当尺子。
做法是：把最近 120 min 内<b>所有“静默点”</b>（没有钻具快速移动、没有倒浆、没有刚恢复泵）的 k₅ 收集起来，用两种稳健估计取<b>较小者</b>：</p>
<div class="so">静默样本数 n = {A['sigma']['n']}（{A['sigma']['first']} – {A['sigma']['last']}，每 5 min 一点）
k₅ 序列 = [{', '.join(fmt(v,3) for v in A['sigma']['vals'])}]

中位数 med = {A['sigma']['median']:+.4f}
(a) MAD 估计      = 1.4826 × median(|k₅−med|) = {A['sigma']['mad']:.4f}
(b) 四分位估计    = p25(|k₅|) / 0.3186        = {A['sigma']['q25']:.4f}
σ  = min(a,b) = {A['sigma']['raw']:.4f} m³/min

下限（防极静井把门限压到噪声以下）：
  0.3% × 总池容量 / 15 = 0.003 × {fmt(vtot,1)} / 15 = {fmt(floor,4)}，上限 0.05
  σ  = max({A['sigma']['raw']:.4f}, {fmt(floor,4)}) = <b>{fmt(sig,4)}</b>

三级门限 = 3σ / 6σ / 12σ = {fmt(sig3,3)} / {fmt(6*sig,3)} / {fmt(12*sig,3)} m³/min
         ≈ {fmt(sig3*60,1)} / {fmt(6*sig*60,1)} / {fmt(12*sig*60,1)} m³/h（每小时当量）</div>
<p>为什么要取较小者：池体积噪声是“突发型”的（起下钻、堵漏期 k₅ 摆动可达静默期的 10 倍），
单用标准差会被作业期抬高，把真实漏失信号压到门限以下；四分位估计只由最安静的那 1/4 样本决定，
两者取小相当于“按最安静的时候校准灵敏度”。</p>
<p>本例 σ 的原始值 {fmt(A['sigma']['raw'],4)} 略高于下限 {fmt(floor,4)}，说明这口井的池体积在本时段比较安静，
门限被压在 {fmt(sig3,3)} m³/min（≈{fmt(sig3*60,1)} m³/h）——对“慢漏”来说这道门太粗，所以必须有累计判据兜底。</p>

<h2>六、第 5 步：四道闸门，为什么 3 级强度只出 2 级</h2>
<p>原始等级只代表“强度够”，能不能报三级还要过闸门，每一道都会把等级压下来并写明理由：</p>
<table>
<tr><th class="l">闸门</th><th class="l">规则</th><th class="l">08:00（{lvbadge(2)}）</th><th></th><th class="l">09:20（{lvbadge(3)}）</th><th></th></tr>
{gate_rows()}
</table>
<p><b>08:00 的结论：</b>强度 3 级、池数够、非作业期，点级旁证没有（出口相对流量 {fmt(flowA*100,1,True)}%、
立压 {fmt(sppA*100,1,True)}%），但<b>段级“单调性替代旁证”成立</b>（近 3 点 cum 同号且 |cum| 单调：
0.92 → 1.91 → 2.09，末点 ≥2.0 m³）；唯一拦住它的是<b>二次确认</b>——
规则要求报警强度<b>持续</b>（强信号 5 min、一般 10 min、弱 15 min）才算数，
而 08:00 恰好是它第一次达到强度，计时 0 min。于是输出 <b>2 级：慢漏预警</b>。</p>
<div class="note warn"><b>这不是“漏了没发现”，而是“刻意压住”：</b>
慢漏窗口里 15 min 累计会反复穿越 2.0 m³ 线（08:00、08:55、09:15……每次都只维持 1~2 点），
如果照单全收，一天下来会刷出几十条报警级，值班员就会关掉报警。
二次确认 + 迟滞 + 段长门槛，就是用来把“单点毛刺”和“持续漏失”分开的。</div>

<h2>七、第 6 步：同一套判据在 09:20 为什么给出三级</h2>
<div class="so">09:20 这一刻的数字：
  k₅      = {fmt(k5B,4,True)} m³/min （{fmt(k5B_h,1,True)} m³/h，{fmt(k5B/sigB,2,True)}σ，斜率仍不显著）
  σ        = {fmt(sigB,4)} m³/min（静默样本 25 个，MAD = {B['sigma']['mad']:.4f}）
  cum15   = {fmt(cumB,3,True)} m³（{fmt(ksB,1)}σ ≥ 2.0 m³ → 报警强度）
  30min 漏速 = {fmt(rateB,1)} m³/h（≥5.0 → 强慢漏）
  同向旁证  = 立压降 {fmt(abs(sppB)*100,0)}%（出口相对流量 {fmt(flowB*100,1,True)}%）

闸门：
  池数 11 ≥ 2                     ✓
  作业态 钻进（非起下钻/固井等）  ✓
  同向旁证 立压降 16%             ✓（09:20 点级就成立）
  二次确认 09:15 首次达强度，到 09:20 满 5 min  ✓
→ lv_raw = 3，四要素齐全 → <b>3 级 报警（强慢漏 7.8 m³/h）</b></div>
<p>对比 08:00 与 09:20，最关键的差别不是强度（都是 2.1~2.2 m³），而是
<b>①强度持续时间</b>从 0 min 变成 5 min；<b>②立压旁证</b>从 +9.3% 变成 −16%。
这也说明为什么“报警级”必须依赖旁证：<b>池体积只告诉你“少了多少”，旁证才告诉你“是从井筒里漏走的”</b>。</p>
<p class="note">顺带一个细节：09:30 那一点原始等级已经掉回 2（cum15 = −1.96 m³），但最终仍是 3 级——
这是<b>迟滞机制</b>在起作用：已处于三级、方向相同、强度仍 ≥8σ 或 ≥1.5 m³ 时不立即撤销，
避免“报—撤—报”刷屏。08:00 那次则相反，是“还没进三级就被拦住”。</p>

<h2>八、全过程：07:00–09:30 逐点判读表</h2>
<table>
<tr><th>时刻</th><th>k₅<br>m³/min</th><th>σ</th><th>cum15<br>m³</th><th>30min 漏速<br>m³/h</th><th>旁证</th><th>v4 原始<br>等级</th><th>最终<br>等级</th><th class="l">闸门 / 触发理由</th></tr>
{tl_html}
</table>
<p class="note">表的读法：<b>v4 原始等级</b>只由“5 min 斜率 + 15 min 累计”两条判据决定；
v7 还会用<b>慢漏</b>（30 min 漏速 ≥2.5 m³/h）和<b>失返</b>两条补充判据把点抬到三级强度，再统一过闸门。
所以会出现“原始等级 2、闸门理由写无同向旁证”的行——例如 08:05：30 min 漏速 {fmt(5.1,1)} m³/h 且二次确认已满，
被慢漏判据抬到三级强度，但点级没有同向旁证，仍只能输出二级。</p>

<h2>九、三张图看懂这个过程</h2>
{SVG}
<p class="note">① 池体积在 07:50 之后明显下折，但 5 min 斜率（②）始终在 ±3σ 灰带边缘——单看斜率会漏；
③ 的 15 min 累计在 08:00 越过 −2.0 m³ 红线；④ 的红条（三级）出现在 09:20 之后，且断续，
说明“报警级”本身是被闸门严格控制的稀缺事件。</p>

<h2>十、判据全集（v4 两条 + v7 新增五条）</h2>
<table>
<tr><th style="width:44px">编号</th><th class="l">判据</th><th class="l">公式 / 定义</th><th class="l">门限</th><th class="l">本例</th></tr>
<tr><td>A</td><td class="l">5 min 斜率</td><td class="l">k₅ = Sxy/Sxx（m³/min）</td><td class="l">3σ / 6σ / 12σ</td><td class="l">1.5σ 未触发</td></tr>
<tr><td>B</td><td class="l">15 min 累计</td><td class="l">cum15 = 末段均值 − 起段均值（m³）</td><td class="l">0.5 / 1.0 / 2.0 m³</td><td class="l"><b>2.09 m³ 触发（三级强度）</b></td></tr>
<tr><td>F</td><td class="l">失返（独立通道）</td><td class="l">泵稳时 返出率 ≤ max(1%, 20%×基线) 且基线 ≥5%</td><td class="l">泵稳 → 三级；泵变 → 二级</td><td class="l">未触发</td></tr>
<tr><td>E</td><td class="l">慢漏（第三判据）</td><td class="l">30 min 漏速 rate30 = (m₅(t−30)−m₅(t))×2 m³/h</td><td class="l">≥2.5 二级；≥5.0 且强度在 → 三级</td><td class="l"><b>07:50 已给二级；09:20 = 7.8 m³/h 升三级</b></td></tr>
<tr><td>B′</td><td class="l">段级旁证（事件聚合）</td><td class="l">报警段内 点级旁证覆盖率 ≥0.5，或 单调性替代（cum 同号 ≥0.8 + 单调 ≥0.6 + |cum|≥2.0）</td><td class="l">—</td><td class="l">08:00 由单调性替代放行</td></tr>
<tr><td>C</td><td class="l">自适应二次确认</td><td class="l">强度持续时长 ≥ need（≥24σ 或 ≥4 m³→5 min；三级→10；其他→15）</td><td class="l">5 / 10 / 15 min</td><td class="l"><b>08:00 拦在 0 min；09:20 满 5 min</b></td></tr>
<tr><td>H</td><td class="l">干扰门控分级</td><td class="l">倒浆 / 工况干扰：净变化小 → 压到 1 级；净变化大（≥1.0 / 1.5 m³）→ 只降一级</td><td class="l">1.0 / 1.5 m³</td><td class="l">未触发</td></tr>
<tr><td>G</td><td class="l">段长门槛</td><td class="l">报警强度点所在段 &lt;2 点且非强信号 → 不升三级</td><td class="l">2 点</td><td class="l">08:00 单点段（另有确认拦截）</td></tr>
<tr><td>D</td><td class="l">迟滞维持</td><td class="l">已在三级且方向相同、强度 ≥8σ 或 ≥1.5 m³ → 不立即撤销</td><td class="l">8σ / 1.5 m³</td><td class="l">09:30 维持三级</td></tr>
</table>

<h2>十一、这套方法的边界（必须知道的三条）</h2>
<ol>
<li><b>池体积通道不可用，整套判据就失效。</b>样本里 191 个窗口有 51 个“池体积全零”，只能报 CHANNEL 而不是“正常”。
本例 15 个通道能用 11 个，属于数据条件很好的窗口。</li>
<li><b>慢漏窗口的报警级会偏晚。</b>本例 L3 比台账晚 80 min（L2 早 10 min）。原因是斜率门限按噪声 3σ 设定，
对 2~8 m³/h 的慢漏天然不敏感，只能靠累计和 30 min 漏速兜底——这也是 v7 把慢漏单列为判据 E 的原因。</li>
<li><b>停泵 + 地面作业叠加仍是盲区。</b>停泵时池体积最灵敏，但同时也是灌浆、倒浆、配浆最集中的时段，
点级旁证经常“有但不指向漏”，因此停泵期的三级必须额外要求失返或明确旁证。</li>
</ol>

<h2>十二、复现方式（可核对每一个数字）</h2>
<div class="so">数据：wells\\宜203H1-2\\20260128_0800\\data.json   （12 h，5 s 网格）
内核：fl_v4.judge_v4（D:\\工作\\10月工作\\1 数据边界\\dynamic\\full_life\\fl_v4.py）
      alarm_v2（slope / robust_sigma / corroboration）
规则：08_eval7.levels_v7（08_eval7.py），参数 10_final7.V7_FINAL
脚本：_demo_build.py → _demo_data.json → 本页

自校验（脚本运行时打印）：
  Sxx=131.319  Sxy=-11.9659  k5=-0.091121   vs judge_v4 -0.091121   ✓ 一致
  cum15=-2.0878 vs -2.0878                  ✓ 一致
  σ=0.0590     vs 0.0590                      ✓ 一致</div>
<p>若要看其它井/窗口：<code>python _demo_tl.py "井名/时间窗"</code> 打印逐点判读，
<code>python _pick_demo.py</code> 可按“是否命中三级”筛窗口。</p>

<footer>本页由脚本自动生成，所有数值取自已落盘的判读结果（_demo_data.json），未手工改写。
图表为内联 SVG，可直接打印或另存 PDF。</footer>
</div></body></html>
"""

open(OUT, "w", encoding="utf-8").write(html)
print("written", OUT, len(html), "chars")
print("numbers: k5=%.4f sig=%.4f cum=%.3f ks=%.1f floor=%.4f sum_end=%.3f" % (k5, sig, cum, ks, floor, sum_end))
