# -*- coding: utf-8 -*-
"""11_select100.py —— 从 191 个窗口中筛选 100 个"数据齐全、可完整说明问题"的窗口

筛选条件（全部为客观、与判读结果无关的条件）：
  S1 出口相对流量通道可用（泵在打时段内过半采样点返出率 >2%）——外部旁证可判
  S2 可用单池 ≥ 3 个（不取仅过 2 个门槛的边沿井）
  S3 数据质量不足（DATAQ）判读点占比 ≤ 10%
  S4 判读点数 ≥ 100（12 h 窗内数据完整，无大段缺数）
  S5 外部同向旁证覆盖率 ≥ 1.5%（窗口内确有可用的外部旁证样本）
满足 S1—S5 的窗口按"数据完整度得分"排序取前 100：
  score = 0.4·池数(归一) + 0.3·(1−DATAQ 占比) + 0.3·旁证覆盖率(归一)

输出：sel100.json（入选 100 个窗口 + 逐窗口质量指标 + 淘汰原因统计）
"""
import os, json, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
FEATS = os.path.join(HERE, "feats7.json")
OUT = os.path.join(HERE, "sel100.json")

S1 = dict(flow=True)
S2 = dict(npool=3)
S3 = dict(dataq=0.10)
S4 = dict(npts=100)
S5 = dict(ev=0.015)
TOPN = 100


def main():
    F = json.load(open(FEATS, encoding="utf-8"))
    idx = {k: i for i, k in enumerate(F["schema"])}
    rows = []
    for key, c in F["cases"].items():
        pts = c["rows"]
        if not pts:
            rows.append(dict(key=key, well=c["well"], leak_t=c["leak_t"], ok=False,
                             reasons=["无判读点"], n=0))
            continue
        n = len(pts)
        t0 = pts[0][idx["t"]] - 3600000
        lt = c["lt"]
        lo, hi = lt - 1800000, lt + 4 * 3600000
        evw = [r for r in pts if lo <= r[idx["t"]] <= hi]
        dataq = sum(1 for r in pts if r[idx["dataq"]])
        ev = sum(1 for r in pts if r[idx["ev_ext"]])
        stop = sum(1 for r in pts if r[idx["pstate"]] == 0)
        reasons = []
        if S1["flow"] and not c["flow_usable"]:
            reasons.append("出口返出率通道不可用")
        if c["n_pool"] < S2["npool"]:
            reasons.append("可用单池<3")
        if dataq / n > S3["dataq"]:
            reasons.append("DATAQ>10%")
        if n < S4["npts"]:
            reasons.append("判读点<100")
        if ev / n < S5["ev"]:
            reasons.append("外部旁证覆盖<1.5%")
        rows.append(dict(key=key, well=c["well"], leak_t=c["leak_t"], ok=not reasons,
                         reasons=reasons, n=n, n_pool=c["n_pool"], vtotal=c["vtotal"],
                         flow=bool(c["flow_usable"]), dataq=dataq / n,
                         stop_ratio=stop / n, ev=ev / n, ev_cnt=ev, dataq_cnt=dataq,
                         evw_n=len(evw),
                         evw_pump=sum(1 for r in evw if r[idx["pstate"]] == 1),
                         t0=t0, lt=lt))

    ok = [r for r in rows if r["ok"]]
    print("总窗口 %d：满足 S1—S5 的 %d 个" % (len(rows), len(ok)))
    # 归一化后打分
    nps = [r["n_pool"] for r in ok]
    evs = [r["ev"] for r in ok]
    np_min, np_max = min(nps), max(nps)
    ev_min, ev_max = min(evs), max(evs)
    for r in ok:
        r["score"] = round(0.4 * (r["n_pool"] - np_min) / max(1e-9, np_max - np_min)
                           + 0.3 * (1 - r["dataq"] / 0.10)
                           + 0.3 * (r["ev"] - ev_min) / max(1e-9, ev_max - ev_min), 4)
    ok.sort(key=lambda r: (-r["score"], -r["n_pool"], r["dataq"]))
    sel = ok[:TOPN]
    print("取前 %d 个：池数中位 %.0f、DATAQ 中位 %.1f%%、旁证覆盖中位 %.1f%%、停泵占比中位 %.0f%%" %
          (len(sel), statistics.median([r["n_pool"] for r in sel]),
           100 * statistics.median([r["dataq"] for r in sel]),
           100 * statistics.median([r["ev"] for r in sel]),
           100 * statistics.median([r["stop_ratio"] for r in sel])))
    cut = ok[TOPN:]
    if cut:
        print("达标但未入选 %d 个（并列/排序靠后）" % len(cut))

    # 淘汰原因统计
    from collections import Counter
    cnt = Counter()
    for r in rows:
        for x in r["reasons"]:
            cnt[x] += 1
    print("淘汰原因：", dict(cnt))

    # 入选集与全量集的质量对比
    allr = [r for r in rows if r["n"] > 0]
    def med(rs, k):
        return round(statistics.median([r[k] for r in rs]), 4)
    comp = dict(
        n_all=len(allr), n_sel=len(sel),
        all=dict(n_pool=med(allr, "n_pool"), dataq=med(allr, "dataq"),
                 stop=med(allr, "stop_ratio"), ev=med(allr, "ev")),
        sel=dict(n_pool=med(sel, "n_pool"), dataq=med(sel, "dataq"),
                 stop=med(sel, "stop_ratio"), ev=med(sel, "ev")),
    )
    print("全量中位：池 %.0f / DATAQ %.1f%% / 停泵 %.0f%% / 旁证 %.1f%%" %
          (comp["all"]["n_pool"], 100 * comp["all"]["dataq"], 100 * comp["all"]["stop"],
           100 * comp["all"]["ev"]))
    print("入选中位：池 %.0f / DATAQ %.1f%% / 停泵 %.0f%% / 旁证 %.1f%%" %
          (comp["sel"]["n_pool"], 100 * comp["sel"]["dataq"], 100 * comp["sel"]["stop"],
           100 * comp["sel"]["ev"]))

    out = dict(criteria=dict(S1=S1, S2=S2, S3=S3, S4=S4, S5=S5, topn=TOPN),
               n_total=len(rows), n_pass=len(ok),
               keys=[r["key"] for r in sel],
               selected=sel, all_rows=rows, reject_reasons=dict(cnt), compare=comp)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("→ sel100.json")


if __name__ == "__main__":
    main()
