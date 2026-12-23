# -*- coding: utf-8 -*-
"""挑选「井漏特征明显」的窗口 + 逐判据回放明细 → cases.json

判据（客观、可复算）：
  ① 台账明确（漏速≥8 m³/h 或工况文本含“失返/漏速”）
  ② 池体积出现台阶：漏前 2 h 与漏后 1 h 的中位差 ≥ 2 m³（方向为降）
  ③ 干净池 ≥4 个（池体积判据有效）
然后按「突漏失返 / 中速漏 / 慢漏 / 起下钻期漏」四类各选一个代表。
"""
import sys, os, json, statistics
from datetime import datetime
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
BASE = os.path.join(RT, "full_life")
sys.path.insert(0, BASE); sys.path.insert(0, RT)
import fl_core as C
import fl_v4 as V4
from hist_replay import PIT_KEYS

KEYS = (PIT_KEYS + ["PITTOT", "PIT_DRILL_DRILL", "GAINLOSSTOT", "DEPTH", "BITDEP", "BLOCKCOMP",
                    "FLOWIN", "FLOWOUTPC", "OUTLETFLOW", "OUTLETDENSITY", "CASPR", "SPP",
                    "STROKESUM", "PUMP1", "PUMP2", "PUMP3", "WOB", "ROP", "TGAS_OUT", "TORQUE"])


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


def recon_series(sw, clean, excl):
    try:
        sw.ensure_meta(gap_min_s=V4.V4CFG["dataq_gap_min"] * 60.0,
                       jump_m3=V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                       keys=list(PIT_KEYS) + ["PITTOT"])
    except Exception:
        sw.gaps, sw.jumps = {}, {}
    win = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, KEYS)
    return V4.recon_v4(sw, win, 0, clean, excl, V4.V4CFG)[0]


def main():
    V = json.load(open(os.path.join(HERE, "v6.json"), encoding="utf-8"))
    REC = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
    recs = {(r["well"], (r["t"] or "")[:16]): r for r in REC}
    cand = []
    for key, r in V.items():
        if r["pools"] < 4 or r["n_pts"] < 60:
            continue
        meta = json.load(open(os.path.join(HERE, "wells", r["well"], r["folder"], "data.json"),
                              encoding="utf-8"))
        sw = C.StreamWell(os.path.join(HERE, "wells", r["well"], r["folder"], "data.json"))
        clean = r["clean"]
        ser = recon_series(sw, clean, [])
        if not ser:
            continue
        lt = r["lt"]
        pre = [v for t, v in ser if lt - 2 * 3600000 <= t < lt - 10 * 60000]
        post = [v for t, v in ser if lt + 10 * 60000 <= t < lt + 3600000]
        if len(pre) < 30 or len(post) < 30:
            continue
        drop = statistics.median(pre) - statistics.median(post)
        tk = "%s-%s-%s %s:%s" % (r["folder"][0:4], r["folder"][4:6], r["folder"][6:8],
                                 r["folder"][9:11], r["folder"][11:13])
        rr = recs.get((r["well"], tk)) or {}
        rate = rr.get("rate_m3h") or 0
        lost = any(k in (rr.get("ops_raw") or "") for k in ("失返", "无返出", "失返"))
        # 工况覆盖：漏前 1 h 内是否起下钻
        ops = {x[8] for x in r["variants"]["v4"]["tl"] if lt - 3600000 <= x[0] < lt}
        cand.append(dict(key=key, well=r["well"], folder=r["folder"], leak_t=r["leak_t"],
                         pools=r["pools"], drop=round(drop, 2), rate=rate, lost_return=lost,
                         ops_pre=sorted(ops), n_pts=r["n_pts"],
                         v4=r["variants"]["v4"]["hit3"], v5=r["variants"]["v5"]["hit3"],
                         v6=r["variants"]["v6"]["hit3"],
                         rec=dict(depth=rr.get("depth"), form=rr.get("form"),
                                  cause=(rr.get("cause") or "")[:400],
                                  ops_raw=(rr.get("ops_raw") or "")[:600],
                                  measures=(rr.get("measures") or "")[:300],
                                  vol=rr.get("vol_m3"))))
    print("  过池数/曲线闸门：%d" % len(cand))
    c2 = [c for c in cand if c["drop"] >= 2]
    print("  台阶≥2 m³：%d" % len(c2))
    cand = [c for c in c2 if (c["rate"] >= 8 or c["lost_return"])]
    cand.sort(key=lambda c: -(c["drop"] + c["rate"]))
    print("候选 %d 个" % len(cand))
    for c in cand[:25]:
        print("  %-16s %s 掉%6.1f m³  台账漏速%6.1f 失返%s 池%2d ops:%s  v4/v5/v6=%d/%d/%d" % (
            c["well"], c["leak_t"][5:], c["drop"], c["rate"], "是" if c["lost_return"] else "否",
            c["pools"], ",".join(c["ops_pre"]), c["v4"], c["v5"], c["v6"]))
    json.dump(cand, open(os.path.join(HERE, "case_candidates.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
