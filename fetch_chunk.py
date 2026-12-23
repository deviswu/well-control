# -*- coding: utf-8 -*-
"""单块取数（供进程级并行的看门狗调度）：well c0 outpath
成功后在 stdout 打印 OK <points>；失败打印 ERR <msg>；已存在则 SKIP。
"""
import sys, os, json, time
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
sys.path.insert(0, RT)
import rt_hist_fetch as F

CHUNK_H = 2
GROUP = 12
PARAMS = (["PIT%d" % i for i in range(1, 15)] +
          ["PITTOT", "PIT_DRILL_DRILL", "GAINLOSSTOT", "DEPTH", "BITDEP", "BLOCKCOMP",
           "FLOWIN", "FLOWOUTPC", "OUTLETFLOW", "OUTLETDENSITY", "CASPR", "SPP",
           "STROKESUM", "PUMP1", "PUMP2", "PUMP3", "WOB", "ROP", "TGAS_OUT", "TORQUE"])


def main():
    well, c0, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    if os.path.exists(out):
        print("SKIP")
        return
    wid = json.load(open(os.path.join(HERE, "wid_map.json"), encoding="utf-8"))[well]
    api = F.Api()
    px = {"http": api.proxy, "https": api.proxy} if api.proxy else {"http": None, "https": None}
    c1 = c0 + CHUNK_H * 3600000
    res = {}
    for i in range(0, len(PARAMS), GROUP):
        grp = PARAMS[i:i + GROUP]
        ok = False
        for attempt in range(2):
            try:
                r = requests.get(api.base + "/drilling/drillDataByField",
                                 params={"wellId": wid, "startTime": c0, "endTime": c1,
                                         "paramNames": ",".join(grp)},
                                 headers={"Authorization": api.tok}, proxies=px,
                                 timeout=(10, 40))
                j = r.json()
                for k, arr in (j.get("data") or {}).items():
                    pts = []
                    for it in (arr or []):
                        try:
                            pts.append([int(it.get("time")), float(it.get("value"))])
                        except Exception:
                            pass
                    if pts:
                        res.setdefault(k, []).extend(sorted(set(tuple(x) for x in pts)))
                ok = True
                break
            except Exception as e:
                if attempt == 1:
                    print("ERR 组%s %s" % (grp[0], str(e)[:60]))
                time.sleep(1)
    tmp = out + ".tmp"
    json.dump({k: v for k, v in res.items()}, open(tmp, "w", encoding="utf-8"))
    os.replace(tmp, out)
    print("OK %d" % sum(len(v) for v in res.values()))


if __name__ == "__main__":
    main()
