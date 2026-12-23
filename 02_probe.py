# -*- coding: utf-8 -*-
"""探测：台账每口井 → EISC wellId + 井漏时刻附近是否有历史时序数据

输出 availability.json：{井: {well: , wellId:, recs: n, probes: [{t, ok, chans}]}}
"""
import sys, os, json, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
sys.path.insert(0, RT)
import rt_hist_fetch as F

CORE = ["PITTOT", "PIT1", "PIT2", "SPP", "FLOWIN", "FLOWOUTPC", "DEPTH", "PUMP1"]
recs = json.load(open(os.path.join(HERE, "records.json"), encoding="utf-8"))
by_well = {}
for r in recs:
    by_well.setdefault(r["well"], []).append(r)


def ms(s):
    return F.ms(s)


def probe_one(api, well):
    rs = [r for r in by_well[well] if r["t"]]
    out = dict(well=well, n_recs=len(by_well[well]), wellId=None, probes=[])
    if not rs:
        out["note"] = "无时间"
        return out
    rs.sort(key=lambda r: r["t"])
    try:
        out["wellId"] = api.wid(well)
    except Exception:
        # 模糊再试一次
        try:
            lst = api.cli.get("/well/wellIdList", {"wellNames": well, "ifVague": "true"}).get("data") or []
            if lst:
                out["wellId"] = lst[0]["wellId"]
                out["fuzzy"] = lst[0].get("wellName")
        except Exception as e:
            out["note"] = "无井ID %s" % e
            return out
    if not out["wellId"]:
        out["note"] = "无井ID"
        return out
    # 取最晚 3 条记录各探 40 min
    for r in rs[-3:]:
        t1 = datetime.strptime(r["t"], "%Y-%m-%d %H:%M")
        t0 = t1 - timedelta(minutes=40)
        ok, chans = False, {}
        try:
            d = api.series(out["wellId"], ms(t0.strftime("%Y-%m-%d %H:%M")),
                           ms(t1.strftime("%Y-%m-%d %H:%M")), CORE)
            chans = {k: len(v) for k, v in d.items()}
            ok = bool(chans)
        except Exception as e:
            chans = {"err": str(e)[:80]}
        out["probes"].append(dict(t=r["t"], ok=ok, chans=chans))
    out["any_ok"] = any(p["ok"] for p in out["probes"])
    return out


def main():
    api = F.Api()
    wells = sorted(by_well)
    res = {}
    t_s = time.time()

    def job(w):
        try:
            return w, probe_one(api, w)
        except Exception as e:
            return w, dict(well=w, note="ERR %s" % e, any_ok=False, probes=[])

    with ThreadPoolExecutor(max_workers=6) as ex:
        for i, (w, r) in enumerate(ex.map(job, wells), 1):
            res[w] = r
            flag = "OK " if r.get("any_ok") else "-- "
            detail = ""
            if r.get("probes"):
                p = r["probes"][-1]
                detail = "%s %s" % (p["t"], "ch=%d" % len(p["chans"]) if p["ok"] else p["chans"].get("err", "")[:40])
            print("[%3d/%3d] %s %-18s wid=%-12s %s %s" % (
                i, len(wells), flag, w, r.get("wellId") or "-", r.get("note", ""), detail), flush=True)
            if i % 10 == 0:
                json.dump(res, open(os.path.join(HERE, "availability.json"), "w", encoding="utf-8"),
                          ensure_ascii=False, indent=1)
                print("    ... %.0fs" % (time.time() - t_s), flush=True)
    json.dump(res, open(os.path.join(HERE, "availability.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    ok = [w for w, r in res.items() if r.get("any_ok")]
    print("\n可探测到数据井 %d / %d ；耗时 %.0fs" % (len(ok), len(wells), time.time() - t_s))
    print("、".join(ok))


if __name__ == "__main__":
    main()
