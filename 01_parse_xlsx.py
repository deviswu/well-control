# -*- coding: utf-8 -*-
"""解析 工作簿2.xlsx（井漏台账 330 条 / 204 口井）→ records.json

字段归一化：发生时间/报警时间/结束时间（datetime / Excel 序列号 / 脏字符串），
井号去空白与括注，提取漏速（m³/h）、漏失量（m³）、层位。
"""
import sys, os, json, re, datetime, io
import openpyxl

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
XLSX = os.path.join(HERE, "工作簿2.xlsx")

BASE = datetime.datetime(1899, 12, 30)


def norm_dt(v, hint=None):
    """→ 'YYYY-MM-DD HH:MM' / None"""
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, (int, float)):
        d = BASE + datetime.timedelta(days=float(v))
        if 2000 < d.year < 2100:
            return d.strftime("%Y-%m-%d %H:%M")
        return None
    s = str(v).strip()
    if not s:
        return None
    m = re.match(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日]?\s*(\d{1,2})?:?(\d{1,2})?", s)
    if m:
        y, mo, d, hh, mm = m.groups()
        return "%04d-%02d-%02d %02d:%02d" % (int(y), int(mo), int(d), int(hh or 0), int(mm or 0))
    # 脏数据：只有“8月23” → 用 hint 年份补
    m = re.match(r"(\d{1,2})月(\d{1,2})", s)
    if m and hint:
        return "%s-%02d-%02d 00:00" % (hint[:4], int(m.group(1)), int(m.group(2)))
    return None


def norm_well(w):
    s = str(w or "").strip().replace("\n", "")
    s = re.sub(r"\s+", "", s)
    # “苏53-S103227C（苏10-32-27C）” → 取括号内规范名
    m = re.search(r"[（(]([^）)]+)[）)]", s)
    if m and len(m.group(1)) >= 3:
        s = m.group(1)
    return s


RATE = [
    r"漏速\s*约?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³|立)?\s*/\s*(?:小时|h|H)",
    r"漏失速度\s*约?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³)?\s*/\s*(?:小时|h|H)",
    r"漏失\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³)\s*/\s*(?:小时|h)",
]
VOL = [r"共漏失\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³)",
       r"累计漏失\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³)",
       r"漏失\s*([0-9]+(?:\.[0-9]+)?)\s*(?:方|m3|m³)(?!\s*/\s*小时)"]
FORM = [r"层位[：:]\s*([^\n，,；;]{1,20})", r"漏失层位[：:]\s*([^\n，,；;]{1,20})",
        r"地层[：:，,]?\s*([^\n，,；;]{1,20})"]
LEAKD = [r"漏失位置[：:]\s*([0-9.]+)\s*m", r"漏点[：:]\s*([0-9.]+)\s*m", r"井深\s*([0-9.]+)\s*m时"]


def first(pat, txt):
    for p in pat:
        m = re.search(p, txt or "", re.I)
        if m:
            return m.group(1).strip()
    return None


def main():
    wb = openpyxl.load_workbook(XLSX, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(c).replace("\n", "") if c is not None else "" for c in rows[0]]
    out = []
    for i, r in enumerate(rows[1:], 1):
        if all(c is None for c in r):
            continue
        d = {hdr[j]: r[j] for j in range(min(len(hdr), len(r)))}
        rec = dict(
            no=d.get("序号"), comp=(str(d.get("钻井公司") or "").strip()),
            well=norm_well(d.get("井号")), well_raw=str(d.get("井号") or "").replace("\n", ""),
            crew=str(d.get("队号") or "").strip(),
            t=norm_dt(d.get("发生时间")), talarm=norm_dt(d.get("报警时间")),
            tend=norm_dt(d.get("结束时间")),
            depth=d.get("当前井深（米）"), bitpos=d.get("钻头位置（米）"),
            ops_raw=str(d.get("发生时工况") or ""), ops_cur=str(d.get("当前工况") or ""),
            cause=str(d.get("分析原因") or ""), measures=str(d.get("针对性措施/下步措施") or ""),
            feed=str(d.get("现场反馈结果") or ""), res=str(d.get("结果") or ""),
        )
        blob = "\n".join([rec["ops_raw"], rec["cause"], rec["measures"], rec["feed"]])
        rec["rate_m3h"] = float(first(RATE, blob)) if first(RATE, blob) else None
        rec["vol_m3"] = float(first(VOL, blob)) if first(VOL, blob) else None
        rec["form"] = first(FORM, blob)
        rec["leak_depth"] = float(first(LEAKD, blob)) if first(LEAKD, blob) else None
        # 堵漏动作关键词
        rec["kw"] = [k for k in ("堵漏", "承压", "失返", "溢流", "气侵", "卡钻", "起钻", "下钻",
                                 "循环", "钻进", "静止", "配浆", "倒罐", "漏速") if k in blob]
        out.append(rec)
    # 年份补全：脏时间用同井其它记录年份
    yrs = {}
    for r in out:
        if r["t"]:
            yrs.setdefault(r["well"], set()).add(r["t"][:4])
    for r in out:
        if not r["t"]:
            hint = sorted(yrs.get(r["well"], ["2026"]))[-1]
            r["t"] = norm_dt(r.get("_rawt"), hint) if r.get("_rawt") else None
    out = [r for r in out if r["well"]]
    json.dump(out, open(os.path.join(HERE, "records.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("记录 %d 条，井 %d 口" % (len(out), len({r['well'] for r in out})))
    no_t = [r for r in out if not r["t"]]
    print("无有效发生时间 %d 条" % len(no_t))
    yrs = {}
    for r in out:
        yrs[r["t"][:4] if r["t"] else "?"] = yrs.get(r["t"][:4] if r["t"] else "?", 0) + 1
    print("按年：", dict(sorted(yrs.items())))
    print("有漏速 %d 条，有层位 %d 条，有漏失量 %d 条" % (
        sum(1 for r in out if r["rate_m3h"]), sum(1 for r in out if r["form"]),
        sum(1 for r in out if r["vol_m3"])))


if __name__ == "__main__":
    main()
