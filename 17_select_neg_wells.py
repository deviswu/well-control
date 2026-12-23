# -*- coding: utf-8 -*-
"""17_select_neg_wells.py —— 从 EISC 筛选并核验 20 口纯无漏正常钻进负样本井（24 h 窗口）

核验标准：
  A. 日报/钻井日志清洁度：
     1) 日期 D 距离该井台账所有井漏日期均 >= 5 天；
     2) 当日进尺 curDayFootage >= 25.0 m（真实正常钻进，非停工/封存）；
     3) [D-1, D, D+1] 连续 3 日工况文本（workContent + workAbstrct + nextWork + dynamics）
        不含任何异常/干扰关键词：漏、失返、堵、溢、涌、气侵、压井、复杂、事故、卡钻、封存、完井、搬家、固井。
  B. 实时传感器在线探活（10 min 抽检 D 12:00..12:10，若停泵则补检 D 06:00..06:10）：
     - 至少 3 个 PIT 通道有效点 >= 10 且 max > 0.5, min >= -0.5；
     - FLOWOUTPC 有效点 >= 10 且中位数 > 0.02；
     - SPP 有效点 >= 10 且 max > 1e6 Pa；
     - FLOWIN 有效点 >= 10 且 max > 1e-4。
  C. 区块分散：同一 3 字符井名前缀最多选 3 口井（保证覆盖多区块）。

输出：neg_manifest.json
"""
import os
import sys
import json
import time
import statistics
import collections
from datetime import datetime, timedelta
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
sys.path.insert(0, RT)
import rt_hist_fetch as F

BAD_KW = (
    "漏", "失返", "堵", "溢", "涌", "气侵", "压井",
    "复杂", "事故", "卡钻", "封存", "完井", "搬家", "固井",
)
PIT_KEYS = ["PIT%d" % i for i in range(1, 15)]
PROBE_PARAMS = ",".join(PIT_KEYS + ["FLOWIN", "FLOWOUTPC", "SPP"])
TARGET_WELLS = 20
MAX_PER_PREFIX = 3


def parse_date(s):
    if not s:
        return None
    s = str(s).strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def probe_10min(api, px, wid, date_str, hm_str):
    dt0 = datetime.strptime(f"{date_str} {hm_str}", "%Y-%m-%d %H:%M")
    c0 = int(dt0.timestamp() * 1000)
    c1 = c0 + 10 * 60000
    try:
        r = requests.get(
            api.base + "/drilling/drillDataByField",
            params={"wellId": wid, "startTime": c0, "endTime": c1, "paramNames": PROBE_PARAMS},
            headers={"Authorization": api.tok},
            proxies=px,
            timeout=(10, 25),
        )
        data = (r.json().get("data") or {})
    except Exception:
        return False, 0, "请求异常"

    if not isinstance(data, dict) or not data:
        return False, 0, "空数据"

    def vals_of(k):
        out = []
        for it in (data.get(k) or []):
            try:
                v = float(it.get("value"))
                if v == v:
                    out.append(v)
            except Exception:
                pass
        return out

    pits_ok = 0
    for pk in PIT_KEYS:
        vs = vals_of(pk)
        if len(vs) >= 10 and max(vs) > 0.5 and min(vs) >= -0.5:
            pits_ok += 1
    if pits_ok < 3:
        return False, pits_ok, f"有效池{pits_ok}<3"

    fo = vals_of("FLOWOUTPC")
    if len(fo) < 10 or statistics.median(fo) <= 0.02:
        return False, pits_ok, "FLOWOUTPC无有效返出"

    spp = vals_of("SPP")
    if len(spp) < 10 or max(spp) <= 1e6:
        return False, pits_ok, "SPP<=1MPa(疑停泵)"

    fi = vals_of("FLOWIN")
    if len(fi) < 10 or max(fi) <= 1e-4:
        return False, pits_ok, "FLOWIN无有效排量"

    return True, pits_ok, "OK"


def fetch_logs(api, px, wid):
    for ep in ("/drillinglogs/list", "/dateRecord/list"):
        try:
            r = requests.get(
                api.base + ep,
                params={"wellId": wid},
                headers={"Authorization": api.tok},
                proxies=px,
                timeout=(10, 25),
            )
            j = r.json()
            rows = j.get("data") or []
            if rows:
                return rows, ep
        except Exception:
            pass
    return [], ""


def build_candidate_order(wid_map, sel_wells, avail):
    """先按前缀轮询排布 sel100 井（确保已知传感器较好且分散），再补其余 EISC 可达井。"""
    def interleave(wells):
        groups = collections.defaultdict(list)
        for w in sorted(wells):
            groups[w[:3]].append(w)
        out = []
        keys = sorted(groups.keys())
        while True:
            added = False
            for k in keys:
                if groups[k]:
                    out.append(groups[k].pop(0))
                    added = True
            if not added:
                break
        return out

    sel_list = interleave([w for w in sel_wells if w in wid_map])
    other_ok = []
    for w in wid_map:
        if w in sel_wells:
            continue
        av = avail.get(w)
        if isinstance(av, dict) and not av.get("ok", True):
            continue
        other_ok.append(w)
    other_list = interleave(other_ok)
    return sel_list + other_list


def main():
    wid_map = json.load(open(os.path.join(HERE, "wid_map.json"), encoding="utf-8"))
    recs = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
    sel_keys = json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))["keys"]
    sel_wells = set(k.split("/")[0] for k in sel_keys)
    avail = {}
    av_p = os.path.join(HERE, "availability.json")
    if os.path.exists(av_p):
        try:
            avail = json.load(open(av_p, encoding="utf-8"))
        except Exception:
            avail = {}

    leak_dates_by_well = collections.defaultdict(list)
    for r in recs:
        d = parse_date(r.get("t"))
        if d:
            leak_dates_by_well[r["well"]].append(d)

    cands = build_candidate_order(wid_map, sel_wells, avail)
    print(f"候选井共 {len(cands)} 口（优先 sel100 井 {len(sel_wells)} 口），目标选 {TARGET_WELLS} 口", flush=True)

    api = F.Api()
    px = {"http": api.proxy, "https": api.proxy} if api.proxy else {"http": None, "https": None}

    selected = []
    prefix_cnt = collections.Counter()
    stats_rej = collections.Counter()

    for idx, w in enumerate(cands, 1):
        if len(selected) >= TARGET_WELLS:
            break
        pref = w[:3]
        if prefix_cnt[pref] >= MAX_PER_PREFIX:
            continue
        wid = wid_map.get(w)
        if not wid:
            continue

        rows, ep = fetch_logs(api, px, wid)
        if not rows:
            stats_rej["无日报/日志"] += 1
            continue

        by_date = {}
        for row in rows:
            d = parse_date(row.get("curDate") or row.get("recordDate") or row.get("reportDate"))
            if not d:
                continue
            try:
                ft = float(row.get("curDayFootage") or 0.0)
            except Exception:
                ft = 0.0
            txt = " ".join(
                str(row.get(k) or "")
                for k in ("workContent", "workAbstrct", "nextWork", "dynamics", "workContentNext")
            )
            if d not in by_date:
                by_date[d] = dict(ft=ft, txt=txt)
            else:
                by_date[d]["ft"] = max(by_date[d]["ft"], ft)
                by_date[d]["txt"] += " " + txt

        ldates = leak_dates_by_well.get(w, [])
        clean_days = []
        for d in sorted(by_date.keys()):
            if by_date[d]["ft"] < 25.0:
                continue
            if any(abs((d - ld).days) < 5 for ld in ldates):
                continue
            # 检查 [D-1, D, D+1] 三日文本无异常/干扰词
            txt3 = " ".join(
                by_date[dd]["txt"]
                for dd in (d - timedelta(days=1), d, d + timedelta(days=1))
                if dd in by_date
            )
            if any(kw in txt3 for kw in BAD_KW):
                continue
            # 要求前后至少一天也在库（连续作业期）
            if (d - timedelta(days=1) not in by_date) and (d + timedelta(days=1) not in by_date):
                continue
            clean_days.append((d, by_date[d]["ft"], by_date[d]["txt"]))

        if not clean_days:
            stats_rej["无清洁钻进日"] += 1
            continue

        # 优先取中间日期（最多试 2 天）
        mid = len(clean_days) // 2
        try_days = [clean_days[mid]] + ([clean_days[0]] if len(clean_days) > 1 and mid != 0 else [])
        picked = None
        last_why = ""
        for d, ft, txt in try_days:
            d_str = d.strftime("%Y-%m-%d")
            ok, npits, why = probe_10min(api, px, wid, d_str, "12:00")
            if not ok:
                ok, npits, why = probe_10min(api, px, wid, d_str, "06:00")
            if ok:
                dt0 = datetime.strptime(f"{d_str} 00:00", "%Y-%m-%d %H:%M")
                dt1 = dt0 + timedelta(hours=24)
                picked = dict(
                    well=w,
                    wellId=wid,
                    date=d_str,
                    start_ms=int(dt0.timestamp() * 1000),
                    end_ms=int(dt1.timestamp() * 1000),
                    footage=round(ft, 1),
                    n_pits_ok=npits,
                    log_ep=ep,
                    work_summary=txt.strip()[:120],
                )
                break
            last_why = why

        if picked:
            selected.append(picked)
            prefix_cnt[pref] += 1
            print(
                f"[{len(selected):2d}/{TARGET_WELLS}] ✓ {w:16s} {picked['date']} | "
                f"进尺 {picked['footage']:5.1f}m | 池 {picked['n_pits_ok']} | {picked['work_summary'][:45]}",
                flush=True,
            )
        else:
            stats_rej[f"探活失败:{last_why}"] += 1

    print("\n筛选统计:", dict(stats_rej))
    print("区块前缀分布:", dict(prefix_cnt))
    out_p = os.path.join(HERE, "neg_manifest.json")
    json.dump(selected, open(out_p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"→ 已保存 {len(selected)} 口纯无漏正常钻进井到 {out_p}")


if __name__ == "__main__":
    main()
