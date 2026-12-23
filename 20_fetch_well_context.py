# -*- coding: utf-8 -*-
"""20_fetch_well_context.py —— 从 EISC 拉取全部样本井的井身结构、钻头尺寸与计划工况上下文

覆盖：140 正样本窗（86 口井）+ 20 负样本井 + 边31-327，总计约 87 口独立井。
拉取 4 个轻量级接口：
  1) /wellstructure/list -> (wellDepth_m, wellboreSize_mm, spudinNo)
  2) /bitUse/list        -> (tripinMd, tripoutMd, bitSize_mm)
  3) /drillinglogs/list  -> (curDate, curDayMd, curDayFootage, workContent, workAbstrct, nextWork)
  4) /dateRecord/list    -> (curDate, dynamics, curDayMd, curDayFootage) 补充日期段工况

注意：parse_planned_ops() **严禁读取任何井漏/溢流标签词（漏/堵漏/失返等）**，
仅提取客观计划地面作业与测试（承压试验/试压/验漏/固井/下套管/配浆/替浆/倒罐/测井），杜绝未来信息与标签泄漏。

输出：well_context.json
"""
import os
import sys
import re
import json
import math
import time
import collections
from datetime import datetime, timedelta
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
OUT_PATH = os.path.join(HERE, "well_context.json")

# 严格仅限计划地面作业与工程试验关键词（绝对不包含"漏"/"堵漏"/"失返"等事故标签词）
PRESSURE_TEST_KW = ("承压", "试压", "验漏", "地层破裂")
SURFACE_OPS_KW = ("固井", "下套管", "配浆", "替浆", "倒罐", "混浆", "电测", "测井")

SEG_RE = re.compile(r"(\d{1,2}[:：]\d{2})\s*[-~—至]+\s*(\d{1,2}[:：]\d{2})\s*([^0-9\n]*?(?=\d{1,2}[:：]\d{2}\s*[-~—至]|$))")


def _to_float(v):
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _norm_date(s):
    if not s:
        return None
    s = str(s).strip()[:10]
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except Exception:
        return None


def lookup_hole_size_mm(ctx, depth_m):
    """根据当前井深因果查询真实钻头/井眼直径（mm）。
    优先级：1) /bitUse/list 深度区间 [tripinMd, tripoutMd]（取最窄区间）
            2) /wellstructure/list 井身开次 wellDepth >= depth_m - 20
            3) 兜底 215.9 mm (8.5")
    """
    if depth_m is not None and math.isfinite(depth_m):
        best_bit = None
        best_span = 1e18
        for b in (ctx.get("bit_use") or []):
            d0 = b.get("tripinMd")
            d1 = b.get("tripoutMd")
            sz = b.get("bitSize")
            if sz is None or not (50.0 <= sz <= 700.0):
                continue
            if d0 is not None and d1 is not None and d0 - 5.0 <= depth_m <= d1 + 5.0:
                span = max(0.0, d1 - d0)
                if span < best_span:
                    best_span = span
                    best_bit = sz
        if best_bit is not None:
            return float(best_bit)

        ws = sorted(
            [s for s in (ctx.get("wellstructure") or []) if s.get("wellboreSize") and 50.0 <= s["wellboreSize"] <= 700.0 and s.get("wellDepth") is not None],
            key=lambda x: x["wellDepth"],
        )
        for s in ws:
            if depth_m <= s["wellDepth"] + 20.0:
                return float(s["wellboreSize"])
        if ws:
            return float(ws[-1]["wellboreSize"])

    # 若无深度值，取最深/常用钻头尺寸或 215.9
    bits = [b["bitSize"] for b in (ctx.get("bit_use") or []) if b.get("bitSize") and 50.0 <= b["bitSize"] <= 700.0]
    if bits:
        return float(bits[-1])
    return 215.9


def hole_alpha_m3_per_m(d_mm):
    """净新井眼泥浆填充系数 (m³/m)：新井眼截面积减去钻杆钢体截面积。"""
    a_steel = 0.004 if d_mm <= 165.0 else 0.005
    return max(0.010, math.pi * (d_mm / 1000.0) ** 2 / 4.0 - a_steel)


def _classify_op_text(txt):
    if not txt:
        return 0
    if any(kw in txt for kw in PRESSURE_TEST_KW):
        return 2
    if any(kw in txt for kw in SURFACE_OPS_KW):
        return 1
    return 0


def parse_planned_ops(ctx, date_str):
    """解析某钻井日（通常 06:00 至次日 06:00）的计划工程试验/地面作业时段 [(start_ms, end_ms, tag_int)]。
    tag_int: 2 = PRESSURE_TEST, 1 = SURFACE_OPS。
    """
    logs = [r for r in (ctx.get("logs") or []) if r.get("date") == date_str]
    if not logs:
        return []

    base_d = datetime.strptime(date_str, "%Y-%m-%d")
    out = []
    for rec in logs:
        abstr = str(rec.get("workAbstrct") or "")
        day_txt = " ".join(str(rec.get(k) or "") for k in ("workContent", "dynamics"))
        segs = SEG_RE.findall(abstr)
        if segs:
            # 判断是否为 06:00-06:00 钻井日制
            first_h = int(segs[0][0].replace("：", ":").split(":")[0])
            drilling_day_mode = (4 <= first_h <= 9)
            prev_end_min = None
            for t1_s, t2_s, desc in segs:
                tag = _classify_op_text(desc)
                h1, m1 = map(int, t1_s.replace("：", ":").split(":"))
                h2, m2 = map(int, t2_s.replace("：", ":").split(":"))
                s_min = h1 * 60 + m1
                e_min = h2 * 60 + m2
                if drilling_day_mode and s_min < first_h * 60:
                    s_min += 1440
                if e_min <= s_min:
                    e_min += 1440
                if prev_end_min is not None and s_min < prev_end_min - 60:
                    s_min += 1440
                    if e_min <= s_min:
                        e_min += 1440
                prev_end_min = e_min
                if tag > 0:
                    t_a = int((base_d + timedelta(minutes=s_min)).timestamp() * 1000)
                    t_b = int((base_d + timedelta(minutes=e_min)).timestamp() * 1000)
                    out.append((t_a, t_b, tag))
        else:
            # 无小时分段时，按全天计划工况（06:00 ~ 次日 06:00）兜底
            tag = _classify_op_text(abstr + " " + day_txt)
            if tag > 0:
                t_a = int((base_d + timedelta(hours=6)).timestamp() * 1000)
                t_b = int((base_d + timedelta(hours=30)).timestamp() * 1000)
                out.append((t_a, t_b, tag))

        # 若分时文本没匹配到承压试验，但当日概括/dynamics 里明确包含承压试验等整日标注，补充日级标志
        day_tag = _classify_op_text(day_txt)
        if day_tag == 2 and not any(x[2] == 2 for x in out):
            t_a = int((base_d + timedelta(hours=6)).timestamp() * 1000)
            t_b = int((base_d + timedelta(hours=30)).timestamp() * 1000)
            out.append((t_a, t_b, 2))
    return out


def build_ops_mask(ctx, ts_arr):
    """给定 1 min 时间戳数组 ts_arr，生成逐分钟计划工况掩码（0=正常，1=地面作业，2=承压/试压）。"""
    n = len(ts_arr)
    mask = [0] * n
    if n == 0 or not ctx:
        return mask
    d0 = datetime.fromtimestamp(int(ts_arr[0]) / 1000.0).date() - timedelta(days=1)
    d1 = datetime.fromtimestamp(int(ts_arr[-1]) / 1000.0).date() + timedelta(days=1)
    intervals = []
    cur = d0
    while cur <= d1:
        intervals.extend(parse_planned_ops(ctx, cur.strftime("%Y-%m-%d")))
        cur += timedelta(days=1)
    if not intervals:
        return mask
    for i, t in enumerate(ts_arr):
        ti = int(t)
        best = 0
        for a, b, tag in intervals:
            if a <= ti <= b and tag > best:
                best = tag
        mask[i] = best
    return mask


def fetch_well(api, px, well, wid):
    def get_list(ep):
        for attempt in range(2):
            try:
                r = requests.get(
                    api.base + ep,
                    params={"wellId": wid},
                    headers={"Authorization": api.tok},
                    proxies=px,
                    timeout=(10, 25),
                )
                return r.json().get("data") or []
            except Exception:
                time.sleep(0.5)
        return []

    ws_raw = get_list("/wellstructure/list")
    ws = []
    for row in ws_raw:
        sz = _to_float(row.get("wellboreSize"))
        dp = _to_float(row.get("wellDepth"))
        if sz is not None or dp is not None:
            ws.append(dict(spudinNo=row.get("spudinNo") or "", wellDepth=dp, wellboreSize=sz))

    bu_raw = get_list("/bitUse/list")
    bu = []
    for row in bu_raw:
        sz = _to_float(row.get("bitSize"))
        d0 = _to_float(row.get("tripinMd"))
        d1 = _to_float(row.get("tripoutMd"))
        if sz is not None:
            bu.append(dict(tripinMd=d0, tripoutMd=d1, bitSize=sz))

    dl_raw = get_list("/drillinglogs/list")
    dr_raw = get_list("/dateRecord/list")

    by_date = {}
    for row in dl_raw:
        d = _norm_date(row.get("curDate") or row.get("currentsDate"))
        if not d:
            continue
        by_date.setdefault(d, dict(date=d, md=_to_float(row.get("curDayMd")),
                                   ft=_to_float(row.get("curDayFootage")),
                                   workContent="", workAbstrct="", dynamics=""))
        if row.get("workContent"):
            by_date[d]["workContent"] += " " + str(row.get("workContent"))
        if row.get("workAbstrct"):
            by_date[d]["workAbstrct"] += " " + str(row.get("workAbstrct"))

    for row in dr_raw:
        d = _norm_date(row.get("curDate") or row.get("recordDate") or row.get("reportDate"))
        if not d:
            continue
        by_date.setdefault(d, dict(date=d, md=_to_float(row.get("curDayMd")),
                                   ft=_to_float(row.get("curDayFootage")),
                                   workContent="", workAbstrct="", dynamics=""))
        if row.get("dynamics"):
            by_date[d]["dynamics"] += " " + str(row.get("dynamics"))

    logs = [by_date[d] for d in sorted(by_date.keys())]
    return dict(well=well, wellId=wid, wellstructure=ws, bit_use=bu, logs=logs)


def main():
    f7 = json.load(open(os.path.join(HERE, "feats7.json"), encoding="utf-8"))
    neg_meta = json.load(open(os.path.join(HERE, "neg_fetch_meta.json"), encoding="utf-8"))
    wid_map = json.load(open(os.path.join(HERE, "wid_map.json"), encoding="utf-8"))

    target_wells = {}
    for k, c in f7["cases"].items():
        if c["rows"] and c["n_pool"] >= 2:
            w = c["well"]
            if w in wid_map:
                target_wells[w] = wid_map[w]
    for m in neg_meta:
        w = m["well"]
        if w in wid_map:
            target_wells[w] = wid_map[w]
    target_wells["边31-327"] = "LH00034320"

    old = {}
    if os.path.exists(OUT_PATH):
        try:
            old = json.load(open(OUT_PATH, encoding="utf-8"))
        except Exception:
            old = {}

    todo = [(w, wid) for w, wid in sorted(target_wells.items()) if w not in old]
    print(f"目标独立井 {len(target_wells)} 口 | 已缓存 {len(old)} | 待拉取 {len(todo)}", flush=True)

    if todo:
        sys.path.insert(0, RT)
        import rt_hist_fetch as F
        api = F.Api()
        px = {"http": api.proxy, "https": api.proxy} if api.proxy else {"http": None, "https": None}
        t0 = time.time()
        for i, (w, wid) in enumerate(todo, 1):
            old[w] = fetch_well(api, px, w, wid)
            if i % 15 == 0 or i == len(todo):
                json.dump(old, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False)
                print(f"  [{i:2d}/{len(todo)}] {w:16s} ({time.time() - t0:.1f}s)", flush=True)
        json.dump(old, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False)

    # 覆盖率与解析自检
    n_tot = len(target_wells)
    n_ws = sum(1 for w in target_wells if old[w].get("wellstructure"))
    n_bu = sum(1 for w in target_wells if old[w].get("bit_use"))
    n_lg = sum(1 for w in target_wells if old[w].get("logs"))
    bit_sizes = collections.Counter()
    for w in target_wells:
        for b in old[w].get("bit_use") or []:
            bit_sizes[round(b["bitSize"], 1)] += 1
    print(f"\n覆盖率统计 ({n_tot} 口井):")
    print(f"  /wellstructure/list: {n_ws}/{n_tot} ({100*n_ws/n_tot:.1f}%)")
    print(f"  /bitUse/list       : {n_bu}/{n_tot} ({100*n_bu/n_tot:.1f}%)")
    print(f"  /drillinglogs|date : {n_lg}/{n_tot} ({100*n_lg/n_tot:.1f}%)")
    print(f"  常见钻头尺寸 (mm)  : {bit_sizes.most_common(10)}")

    # 检验 宁209HL59-1 2024-09-29 是否正确解析出承压试验
    if "宁209HL59-1" in old:
        ivs = parse_planned_ops(old["宁209HL59-1"], "2024-09-29")
        fmt = [(datetime.fromtimestamp(a / 1000).strftime("%m-%d %H:%M"),
                datetime.fromtimestamp(b / 1000).strftime("%m-%d %H:%M"), tag)
               for a, b, tag in ivs]
        print(f"  自检 宁209HL59-1 (2024-09-29) 计划工况解析: {fmt}")


if __name__ == "__main__":
    main()
