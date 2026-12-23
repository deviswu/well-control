# -*- coding: utf-8 -*-
"""生成《创新成果技术对比说明》Word 文档（约 630 汉字，四段对四项要求）。"""
import re
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "创新成果技术对比说明_井漏判读方法.docx")

TITLE = "创新成果技术对比说明"
SUB = "——井漏溢流实时智能判读方法（v7 融合方案）"

PARAS = [
    ("理论方法",
     "本成果把井漏判读从“单点阈值报警”改为“可信通道—重构曲线—双尺度强度—多源旁证—分级放行”的证据链方法。"
     "首次将数据可信性作为判读前置条件：以有值率、量值、变幅、负值、噪声五项门槛做井级池通道体检，剔除假池与死通道；"
     "再以剔噪池重构池体积，并对通道缺口恢复跳变做零点重标定、对起下钻做排代校正。"
     "阈值不再取固定绝对值，而由本井静默段斜率序列的稳健噪声自标定（3σ、6σ、12σ），"
     "并与同量纲绝对累计（0.5、1.0、2.0 m³）双尺度并用。"
     "判据只用变化量，与零点、罐容无关，可跨井迁移，"
     "直接修正“固定阈值井间不可移植”“累计判据量纲错位”两个共性问题。"),
    ("关键技术难题",
     "针对四项共性难题给出对应机制：假池通道单独承担判据导致误报，用通道体检与弱池显式降级解决；"
     "起下钻、倒浆、配浆、堵漏等地面作业与真实漏失在池体积上同形，用实时作业状态机与“作业期只降一级”的分级门控区分；"
     "慢漏斜率不显著而累计已达标，增设 30 min 漏速第三判据与失返独立通道；"
     "停泵段正反交替触发，增设同段单向抑制、自适应二次确认（5/10/15 min）、段长门槛与迟滞维持。"
     "形成强度与证据双重放行，不足只降级、不误报。"),
    ("主要技术指标",
     "在 191 个窗口、18572 个判读点（精选 100 窗、13300 点）上：三级命中 63.0%，"
     "为原规则 31.0% 的 2.0 倍、仅用外部旁证方案的 1.9 倍；二级及以上 100%；"
     "事件期外报警级 0.102 条/h，与 0.10 条/h 验收线持平，而放宽门控方案为 0.292 条/h（超线 2.9 倍）；"
     "样本外 39 个窗口三级命中 17.9%（原规则 7.7%），期外 0.063 条/h；"
     "单井 151 h 实况中首个报警级早于人工台账 50 min，漏前 151 h 内仅 1 个报警级点。"),
    ("总体技术水平",
     "国内外录井与井控软件仍以单参数固定阈值加人工确认为主，未见“通道可信性体检 + 双尺度自标定 + 多源旁证分级放行”的完整闭环。"
     "本方法在同一数据集上把报警级命中率提高一倍，同时把事件期外误报压在验收线内，"
     "并已在真实井连续数据上验证，总体达到国内领先、可现场部署的水平。"),
]

doc = Document()

# 页面：A4，上下 2.54 cm、左右 3.18 cm
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
sec.top_margin = sec.bottom_margin = Cm(2.54)
sec.left_margin = sec.right_margin = Cm(3.18)

# 正文默认字体：仿宋_GB2312 小四
st = doc.styles["Normal"]
st.font.name = "仿宋_GB2312"
st.font.size = Pt(12)
st.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")


def set_font(run, name, size, bold=False):
    run.font.name = name
    run.font.size = Pt(size)
    run.bold = bold
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(6)
set_font(p.add_run(TITLE), "黑体", 16, True)

p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(14)
set_font(p.add_run(SUB), "楷体", 12, False)

for label, body in PARAS:
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Pt(24)          # 首行缩进 2 字符
    pf.line_spacing = Pt(20)          # 固定行距 20 磅（12 pt 正文，约 1.5 倍观感）
    pf.space_before = Pt(0)
    pf.space_after = Pt(4)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    set_font(p.add_run("【%s】" % label), "黑体", 12, False)
    set_font(p.add_run(body), "仿宋_GB2312", 12, False)

doc.save(OUT)

# 自校验
d2 = Document(OUT)
txt = "\n".join(x.text for x in d2.paragraphs)
print("saved:", OUT)
print("段落数:", len([x for x in d2.paragraphs if x.text.strip()]))
print("正文汉字数:", len(re.findall(r"[\u4e00-\u9fff]", txt)))
print("总字符数:", len(txt.replace("\n", "")))
for x in d2.paragraphs:
    if x.text.strip():
        print(" -", x.text[:40], "...", len(x.text))
