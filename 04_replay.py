# -*- coding: utf-8 -*-
"""井漏判读内核 judge_v4 回放（台账每条记录 × 12 h 窗口）

输入：wells/<井>/<记录>/data.json（03_fetch.py 产物）
输出：同目录 analysis.json（逐 5 min 判读时间线 + 事件段 + 相对现场发现时刻的指标）
     results.json（全量汇总，供 HTML 报告用）
"""
import sys, os, json, statistics, argparse, traceback
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
BASE = os.path.join(RT, "full_life")
sys.path.insert(0, BASE); sys.path.insert(0, RT)
import fl_core as C
import alarm_v2 as V2
import fl_v4 as V4

WELLS_DIR = os.path.join(HERE, "wells")
KEYS = (["PIT%d" % i for i in range(1, 15)] +
        ["PITTOT", "PIT_DRILL_DRILL", "GAINLOSSTOT", "DEPTH", "BITDEP", "BLOCKCOMP",
         "FLOWIN", "FLOWOUTPC", "OUTLETFLOW", "OUTLETDENSITY", "CASPR", "SPP",
         "STROKESUM", "PUMP1", "PUMP2", "PUMP3", "WOB", "ROP", "TGAS_OUT", "TORQUE"])
STEP = 300
PRIOR = {}
PRIOR_DEF = 0.0384
try:
    PRIOR = json.load(open(os.path.join(BASE, "out4", "_prior.json"), encoding="utf-8"))
    PRIOR_DEF = statistics.median([v for v in PRIOR.values() if v]) if PRIOR else 0.0384
except Exception:
    pass


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


def run_one(path, well, leak_t):
    sw = C.StreamWell(path)
    ok, why = C.well_sane(sw)
    try:
        disp = V2.fit_displacement(sw, KEYS, cfg=V2.CFG)
    except Exception as e:
        disp = dict(k=None, n=0, note="标定异常 %s" % e)
    if disp.get("k"):
        V2.DISP_ARCHIVE[sw.meta.get("wellId")] = disp
    k_arch = V2.DISP_ARCHIVE.get(sw.meta.get("wellId"), {}).get("k")
    cfg = dict(V4.V4CFG)
    cfg["step_sec"] = STEP
    cfg["sigma_prior"] = PRIOR.get(well) or PRIOR_DEF
    viable, pexcl, pstats = V4.well_pools(sw, cfg)
    st = dict(stop_ms=None, stop_dir=None, clean=[], k5_hist=[])
    st["well_sane"], st["well_sane_why"] = ok, why
    out = []
    ms = sw.t0 + max(cfg["calib_min"], 60) * 60000 // 2
    while ms <= sw.t1:
        r = V4.judge_v4(sw, ms, KEYS, st, cfg)
        rec_last = spp = flowpc = None
        npump = 0
        clean = r.get("clean") or []
        if clean and not r.get("dataq"):
            try:
                win = sw.win(ms, cfg["window_min"], KEYS)
                i0 = sw.i_at(ms - cfg["window_min"] * 60000)
                rec, fb = V4.recon_v4(sw, win, i0, clean, st.get("pool_excl") or [], cfg)
                rec, _ = V2.disp_correct_series(rec, win, cfg, k_arch)
                rec = V2.median_filter(rec, cfg["median_filter"])
                ns = max(1, min(10, len(rec) // 2))
                rec_last = round(statistics.fmean([v for _, v in rec[-ns:]]), 3)
                n = max(1, len(win) // 3)
                sp = [d["SPP"] for _, d in win if "SPP" in d]
                if len(sp) >= 6:
                    spp = round(statistics.median(sp[-n:]) / 1e6, 3)
                fp = [d["FLOWOUTPC"] for _, d in win if "FLOWOUTPC" in d]
                if len(fp) >= 6:
                    flowpc = round(statistics.median(fp[-n:]) * 100, 2)
                for pk in ("PUMP1", "PUMP2", "PUMP3"):
                    vs = [d[pk] for _, d in win if pk in d]
                    if vs and max(vs) > 0.05:
                        npump += 1
            except Exception:
                pass
        ev = r.get("evidence") or {}
        out.append(dict(t=ms, lv=r.get("lv", 0), dir=r.get("dir", ""), why=r.get("why", ""),
                        k5=round(r["k5"], 4) if r.get("k5") is not None else None,
                        sigma=r.get("sigma"), ks=r.get("ks"),
                        cum15=round(r.get("cum15") or 0.0, 3), rec=rec_last,
                        spp=spp, flowpc=flowpc, npump=npump, pstate=r.get("pstate"),
                        rt_ops=r.get("rt_ops", ""), npool=len(clean),
                        dataq=bool(r.get("dataq")), cold=bool(r.get("cold")),
                        l3_block=r.get("l3_block", ""), persist=r.get("persist"),
                        note=(r.get("note") or "")[:200],
                        leak="；".join(ev.get("leak_ev") or []), gain="；".join(ev.get("gain_ev") or [])))
        ms += STEP * 1000
    return dict(sw=sw, viable=viable, pexcl=pexcl, pstats=pstats, disp=disp,
                sane=[ok, why], timeline=out, cfg=cfg)


def segs(tl, fn, gap=601000):
    out, cur = [], None
    for r in tl:
        if fn(r):
            if cur and r["t"] - cur[1] <= gap:
                cur[1] = r["t"]; cur[2] += 1
                if abs(r["cum15"]) > abs(cur[3]):
                    cur[3] = r["cum15"]; cur[4] = r["dir"]; cur[6] = r["note"]; cur[7] = r["leak"] or r["gain"]
            else:
                cur = [r["t"], r["t"], 1, r["cum15"], r["dir"], r["t"], r["note"], r["leak"] or r["gain"]]
                out.append(cur)
        else:
            cur = None
    return out


def analyze(folder, well, leak_t):
    p = os.path.join(folder, "data.json")
    if not os.path.exists(p):
        return None
    t_leak = ts(leak_t)
    R = run_one(p, well, leak_t)
    tl = R["timeline"]
    if not tl:
        return None
    L3 = segs(tl, lambda r: r["lv"] >= 3)
    L2 = segs(tl, lambda r: r["lv"] >= 2)
    L1 = segs(tl, lambda r: r["lv"] >= 1)

    def to_ev(s):
        return dict(a=s[0], b=s[1], n=s[2], a_hm=hm(s[0]), b_hm=hm(s[1]),
                    cum=round(s[3], 2), dir=s[4], note=s[6][:220], ev=s[7][:160])

    ev3, ev2, ev1 = [to_ev(x) for x in L3], [to_ev(x) for x in L2], [to_ev(x) for x in L1]
    # 检测判定：三级事件起点落在 [leak-8h, leak+4h]，且方向为「漏」
    hit3 = [e for e in ev3 if t_leak - 8 * 3600000 <= e["a"] <= t_leak + 4 * 3600000]
    hit2 = [e for e in ev2 if t_leak - 8 * 3600000 <= e["a"] <= t_leak + 4 * 3600000]
    pre3 = [e for e in ev3 if e["b"] < t_leak - 30 * 60000]
    pre2 = [e for e in ev2 if e["b"] < t_leak - 30 * 60000]
    first3 = min([e["a"] for e in hit3]) if hit3 else None
    first2 = min([e["a"] for e in hit2]) if hit2 else None
    lead3 = round((t_leak - first3) / 60000) if first3 else None
    lead2 = round((t_leak - first2) / 60000) if first2 else None
    ops = {}
    for r in tl:
        ops[r["rt_ops"] or "未知"] = ops.get(r["rt_ops"] or "未知", 0) + 1
    lv = lambda k: sum(1 for r in tl if r["lv"] == k)
    res = dict(
        well=well, leak_t=leak_t, folder=os.path.basename(folder),
        grid_start=hm(R["sw"].t0), grid_end=hm(R["sw"].t1), n_pts=len(tl),
        sane=R["sane"], viable=R["viable"],
        excluded=[[k, w] for k, w in R["pexcl"]], vtotal=R["pstats"].get("vtotal"),
        sigma_prior=R["cfg"]["sigma_prior"], disp_n=R["disp"].get("n"),
        counts=dict(l1=lv(1), l2=lv(2), l3=lv(3), dataq=sum(1 for r in tl if r["dataq"])),
        ops=ops,
        n_ev=dict(l1=len(ev1), l2=len(ev2), l3=len(ev3)),
        first_l3=first3, first_l2=first2, lead3_min=lead3, lead2_min=lead2,
        hit3=len(hit3) > 0, hit2=len(hit2) > 0,
        pre3=[e for e in pre3], pre2_n=len(pre2),
        ev3=ev3[:20], ev2=sorted(ev2, key=lambda e: -abs(e["cum"]))[:12],
        timeline=tl,
    )
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    only = set(x for x in a.only.split(",") if x)
    jobs = []
    for w in sorted(os.listdir(WELLS_DIR)):
        wd = os.path.join(WELLS_DIR, w)
        if not os.path.isdir(wd):
            continue
        if only and w not in only:
            continue
        for r in sorted(os.listdir(wd)):
            d = os.path.join(wd, r)
            if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "data.json")):
                continue
            jobs.append((d, w, r))
    print("待分析 %d 条记录" % len(jobs))
    allres = []
    outp = os.path.join(HERE, "results.json")
    if os.path.exists(outp):
        try:
            allres = [x for x in json.load(open(outp, encoding="utf-8")) if x.get("well") not in only] if only else []
        except Exception:
            allres = []
    done = {(x["well"], x["folder"]) for x in allres}
    for i, (d, w, r) in enumerate(jobs, 1):
        if (w, os.path.basename(d)) in done and not a.force:
            continue
        meta = json.load(open(os.path.join(d, "data.json"), encoding="utf-8"))
        leak_t = meta.get("leak_t") or "%s-%s-%s %s:%s" % (r[0:4], r[4:6], r[6:8], r[9:11], r[11:13])
        try:
            res = analyze(d, w, leak_t)
        except Exception as e:
            print("× %-14s %s %s" % (w, r, e))
            traceback.print_exc()
            continue
        if not res:
            print("× %-14s %s 空" % (w, r))
            continue
        json.dump(res, open(os.path.join(d, "analysis.json"), "w", encoding="utf-8"),
                  ensure_ascii=False)
        res_slim = {k: v for k, v in res.items() if k != "timeline"}
        allres = [x for x in allres if not (x["well"] == res["well"] and x["folder"] == res["folder"])]
        allres.append(res_slim)
        allres.sort(key=lambda x: (x["well"], x["folder"]))
        json.dump(allres, open(outp, "w", encoding="utf-8"), ensure_ascii=False, indent=None)
        print("[%3d/%3d] %-16s %s | 池%d σ̂%+.4f | L3 %2d L2 %2d | 首报 %s 提前 %s min | 事前L3 %d | 工况 %s" % (
            i, len(jobs), w, res["leak_t"], len(res["viable"]), res["sigma_prior"],
            res["counts"]["l3"], res["counts"]["l2"],
            hm(res["first_l3"]) if res["first_l3"] else "—",
            res["lead3_min"] if res["lead3_min"] is not None else "—",
            len(res["pre3"]),
            " ".join("%s%d" % (k, v) for k, v in sorted(res["ops"].items(), key=lambda x: -x[1])[:3])), flush=True)
    print("\n→ results.json（%d 条）" % len(allres))


if __name__ == "__main__":
    main()
