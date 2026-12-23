# -*- coding: utf-8 -*-
"""多检测器对比：在同一批 12 h 窗口上评估 4 种井漏报警方法

D_v4 : 现方法（judge_v4，见 04_replay.py 的 analysis.json）
D_v5 : judge_v4 改进版（放宽作业门控 + 旁证扩项/强证据豁免 + 二次确认 10→5 min）
D_rate: 漏速分级判据（用重构总池的 5 min 漏速 m³/h 直接分档 2/5/10）
D_bal : 泵量—返出平衡判据（FLOWIN×(1−FLOWOUTPC)，失返/漏失流量 m³/h）

输出：detectors.json（每记录一条，含 5 min 时间线与各自首报时刻）+ metrics.json
"""
import sys, os, json, statistics, argparse, math
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
RT = r"D:\工作\10月工作\1 数据边界\dynamic"
BASE = os.path.join(RT, "full_life")
sys.path.insert(0, BASE); sys.path.insert(0, RT)
import fl_core as C
import alarm_v2 as V2
import fl_v4 as V4
from hist_replay import PIT_KEYS

WELLS_DIR = os.path.join(HERE, "wells")
KEYS = (PIT_KEYS + ["PITTOT", "PIT_DRILL_DRILL", "GAINLOSSTOT", "DEPTH", "BITDEP", "BLOCKCOMP",
                    "FLOWIN", "FLOWOUTPC", "OUTLETFLOW", "OUTLETDENSITY", "CASPR", "SPP",
                    "STROKESUM", "PUMP1", "PUMP2", "PUMP3", "WOB", "ROP", "TGAS_OUT", "TORQUE"])
STEP = 300


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


# ─────────────────────── D_v5：改进版判读 ───────────────────────
V5CFG = dict(V4.V4CFG)
V5CFG.update(
    ops_gate_rt=("起下钻",),        # 放宽：循环/钻进期真实漏失不降级
    l3_confirm_min=5,               # 二次确认 10 → 5 min
)

_orig_corr = V2.corroboration


def corr_v5(wd, ms_end, keys):
    """在 v4 旁证基础上扩项：① 单池最大跌幅（区别于全池同跌的倒罐）② 失返（泵在打但返出≈0）
    ③ 强证据豁免（5 min 内池体积同向变化 ≥1.5 m³ 视为等效旁证）"""
    leak, gain, det = _orig_corr(wd, ms_end, keys)
    w = wd.win(ms_end, 5, keys)
    extra = []
    if len(w) >= 12:
        n = len(w) // 3
        best = 0.0
        for k in PIT_KEYS:
            vs = [d[k] for _, d in w if k in d]
            if len(vs) < 6 or max(vs) <= 0.5:
                continue
            drop = statistics.median(vs[:n]) - statistics.median(vs[-n:])
            best = max(best, drop)
        if best >= 0.4:
            extra.append("单池最大跌 %.2f m³" % best)
        # 失返：泵在打、入口排量有值，出口相对流量 ≈ 0
        fi = [d["FLOWIN"] for _, d in w if "FLOWIN" in d]
        fo = [d["FLOWOUTPC"] for _, d in w if "FLOWOUTPC" in d]
        pu = [max(d.get("PUMP1", 0), d.get("PUMP2", 0), d.get("PUMP3", 0)) for _, d in w]
        if fi and fo and pu:
            if statistics.median(pu[-n:]) > 0.05 and abs(statistics.median(fi[-n:])) > 1e-3:
                fp = statistics.median(fo[-n:])
                if fp < 0.05:
                    extra.append("出口失返（返出 %.1f%%）" % (fp * 100))
        # 强证据：5 min 池体积同向变化
        tot = [sum(d.get(k, 0.0) for k in PIT_KEYS if k in d) for _, d in w]
        if len(tot) >= 6:
            d5 = statistics.median(tot[-n:]) - statistics.median(tot[:n])
            if d5 <= -1.5:
                extra.append("池体积 5min 降 %.1f m³（强证据）" % (-d5))
    if extra:                     # 扩项证据全部属于「漏」方向 → 追加并置位
        det["leak_ev"] = list(det.get("leak_ev") or []) + extra
        leak = True
    return leak, gain, det


def run_v5(path, well, leak_t, sigma_prior):
    sw = C.StreamWell(path)
    ok, why = C.well_sane(sw)
    try:
        disp = V2.fit_displacement(sw, KEYS, cfg=V2.CFG)
    except Exception:
        disp = dict(k=None, n=0)
    if disp.get("k"):
        V2.DISP_ARCHIVE[sw.meta.get("wellId")] = disp
    cfg = dict(V5CFG)
    cfg["step_sec"] = STEP
    cfg["sigma_prior"] = sigma_prior
    V2.corroboration = corr_v5
    st = dict(stop_ms=None, stop_dir=None, clean=[], k5_hist=[])
    st["well_sane"], st["well_sane_why"] = ok, why
    out = []
    ms = sw.t0 + max(cfg["calib_min"], 60) * 60000 // 2
    while ms <= sw.t1:
        r = V4.judge_v4(sw, ms, KEYS, st, cfg)
        ev = r.get("evidence") or {}
        spp = flowpc = None
        npump = 0
        try:
            win = sw.win(ms, cfg["window_min"], KEYS)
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
        out.append(dict(t=ms, lv=r.get("lv", 0), dir=r.get("dir", ""), k5=r.get("k5"),
                        spp=spp, flowpc=flowpc, npump=npump,
                        sigma=r.get("sigma"), ks=r.get("ks"), cum15=r.get("cum15"),
                        rt_ops=r.get("rt_ops", ""), pstate=r.get("pstate"),
                        l3_block=r.get("l3_block", ""), note=(r.get("note") or "")[:200],
                        leak="；".join(ev.get("leak_ev") or [])))
        ms += STEP * 1000
    return out, sw


# ─────────────────────── 公共：重构总池序列 ───────────────────────
def pit_series(sw, cfg):
    viable, pexcl, pstats = V4.well_pools(sw, cfg)
    if not viable:
        return None, [], pstats
    win = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), KEYS)
    try:
        sw.ensure_meta(gap_min_s=cfg["dataq_gap_min"] * 60.0, jump_m3=cfg["rebase_jump_m3"],
                       jump_gap_s=60.0, keys=list(PIT_KEYS) + ["PITTOT"])
    except Exception:
        sw.gaps, sw.jumps = {}, {}
    rec, _ = V4.recon_v4(sw, win, 0, viable, pexcl, cfg)
    try:
        rec, _ = V2.disp_correct_series(rec, win, cfg, None)
    except Exception:
        pass
    return rec, viable, pstats


def step_means(rec, t_start, t_end, step_ms):
    """按 step 网格取均值序列 → [(t, mean)]"""
    idx = {}
    for t, v in rec:
        j = (t - t_start) // step_ms
        idx.setdefault(j, []).append(v)
    return [(t_start + j * step_ms, statistics.fmean(vs)) for j, vs in sorted(idx.items())]


def detect_rate(ser, leak_t):
    """D_rate：5 min 漏速（m³/h）分档；需 2 点同向持续"""
    out, persist = [], 0
    prev = None
    for t, v in ser:
        if prev is None or t - prev[0] > STEP * 1000 * 1.5:
            prev = (t, v); out.append((t, 0.0, 0)); continue
        rate = -(v - prev[1]) / ((t - prev[0]) / 3600000.0)   # m³/h（正=漏）
        lv = 3 if rate >= 10 else (2 if rate >= 5 else (1 if rate >= 2 else 0))
        out.append((t, rate, lv))
        prev = (t, v)
    # 2 点持续
    res = []
    for i, (t, r, lv) in enumerate(out):
        if lv >= 2:
            ok = i > 0 and out[i - 1][2] >= 1 and (out[i - 1][1] > 0) == (r > 0)
            if not ok:
                lv = 1
        res.append((t, r, lv))
    return res


def detect_bal(sw, t_start, t_end):
    """D_bal：泵量—返出平衡 → 漏失流量 m³/h
    · 只在「泵在打（泵冲>0 或入口排量>1 L/s）」且出口返出率通道可用时有效
    · 用「返出率相对基线下降」而非绝对 1−fp：抵消流量计标定偏差
      Q漏 = Q入 × (1 − fp/fp_base)，fp_base = 前 60~15 min 返出率中位
    · 绝对失返（fp<5% 且在打泵）单列为强证据
    """
    out = []
    ms = t_start
    valid_total, zero_total, fmax = 0, 0, 0.0
    hist = []
    while ms <= t_end:
        w = sw.win(ms, 5, KEYS)
        if len(w) < 6:
            out.append((ms, None, 0)); ms += STEP * 1000; continue
        n = len(w) // 3
        fi = [d["FLOWIN"] for _, d in w if "FLOWIN" in d]
        fo = [d["FLOWOUTPC"] for _, d in w if "FLOWOUTPC" in d]
        pu = [max(d.get("PUMP1", 0.0), d.get("PUMP2", 0.0), d.get("PUMP3", 0.0)) for _, d in w]
        if len(fi) < 6 or len(fo) < 6:
            out.append((ms, None, 0)); ms += STEP * 1000; continue
        q = abs(statistics.median(fi[-n:]))            # m³/s
        fp = statistics.median(fo[-n:])                # 0~1 返出率
        pumping = (pu and statistics.median(pu[-n:]) > 0.05) or q > 1e-3
        valid_total += 1
        if fp <= 0.02:
            zero_total += 1
        fmax = max(fmax, fp)
        if not pumping or q < 1e-3:
            out.append((ms, None, 0)); ms += STEP * 1000; continue
        base = statistics.median([v for t_, v in hist[-12:-2]]) if len(hist) >= 4 else None
        hist.append((ms, fp))
        if base is None or base < 0.10:
            out.append((ms, None, 0)); ms += STEP * 1000; continue
        rel = 1.0 - min(1.0, max(0.0, fp / base))
        leak = q * 3600.0 * rel
        if fp < 0.05:
            leak = max(leak, q * 3600.0 * 0.9)      # 绝对失返
        lv = 3 if leak >= 10 else (2 if leak >= 5 else (1 if leak >= 2 else 0))
        out.append((ms, leak, lv))
        ms += STEP * 1000
    usable = valid_total > 0 and zero_total / valid_total < 0.5
    if not usable:
        out = [(t, None, 0) for t, _, _ in out]
    res = []
    for i, (t, r, lv) in enumerate(out):
        if lv >= 2 and not (i > 0 and out[i - 1][2] >= 1):
            lv = 1
        res.append((t, r, lv))
    return res, usable


def first_alarm(tl, leak_t, use_dir="漏", win_back_h=8, win_fwd_h=4):
    """返回 (首报 ms, 提前分钟, 事前报警点数)"""
    first = None
    pre = 0
    for t, lv, d in tl:
        if lv < 2:
            continue
        if d and use_dir and d != use_dir:
            continue
        if t < leak_t - 30 * 60000:
            pre += 1
            continue
        if leak_t - 30 * 60000 <= t <= leak_t + win_fwd_h * 3600000 and first is None:
            first = t
    return first, (round((leak_t - first) / 60000) if first else None), pre


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    jobs = []
    for w in sorted(os.listdir(WELLS_DIR)):
        wd = os.path.join(WELLS_DIR, w)
        if not os.path.isdir(wd):
            continue
        for r in sorted(os.listdir(wd)):
            d = os.path.join(wd, r)
            if os.path.exists(os.path.join(d, "data.json")):
                jobs.append((d, w, r))
    print("记录 %d 条" % len(jobs))
    if a.limit:
        jobs = jobs[:a.limit]
    res_path = os.path.join(HERE, "detectors.json")
    res = {}
    if os.path.exists(res_path):
        try:
            res = json.load(open(res_path, encoding="utf-8"))
        except Exception:
            res = {}
    for i, (d, w, r) in enumerate(jobs, 1):
        key = "%s/%s" % (w, r)
        if key in res:
            continue
        try:
            meta = json.load(open(os.path.join(d, "data.json"), encoding="utf-8"))
            leak_t = meta["leak_t"]
            tl5, sw = run_v5(os.path.join(d, "data.json"), w, leak_t, 0.0384)
            rec, viable, pstats = pit_series(sw, V5CFG)
            ser = step_means(rec, sw.t0 + 300000, sw.t1, STEP * 1000) if rec else []
            rate_tl = detect_rate(ser, ts(leak_t))
            bal_tl, bal_ok = detect_bal(sw, sw.t0 + 300000, sw.t1)
            lt = ts(leak_t)
            v5_tl = [(x["t"], x["lv"], x["dir"]) for x in tl5]
            f5, lead5, pre5 = first_alarm(v5_tl, lt)
            fr, leadr, prer = first_alarm([(t, lv, "漏") for t, _, lv in rate_tl], lt)
            fb, leadb, preb = first_alarm([(t, lv, "漏") for t, _, lv in bal_tl], lt)
            an = {}
            ap_ = os.path.join(d, "analysis.json")
            if os.path.exists(ap_):
                an = json.load(open(ap_, encoding="utf-8"))
            f4 = an.get("first_l3") or an.get("first_l2")
            res[key] = dict(
                well=w, folder=r, leak_t=leak_t, n_pts=len(tl5),
                v4=dict(first=f4, lead=an.get("lead3_min") if an.get("first_l3") else an.get("lead2_min"),
                        l3=an.get("counts", {}).get("l3"), l2=an.get("counts", {}).get("l2"),
                        l3_hit=bool(an.get("first_l3")), l2_hit=bool(an.get("first_l2")),
                        pre3=len(an.get("pre3") or []), pre2=an.get("pre2_n"),
                        ops=an.get("ops"), viable=an.get("viable"), vtotal=an.get("vtotal")),
                v5=dict(first=f5, lead=lead5, pre=pre5,
                        l3=sum(1 for x in tl5 if x["lv"] >= 3), l2=sum(1 for x in tl5 if x["lv"] == 2)),
                rate=dict(first=fr, lead=leadr, pre=prer, n=len(rate_tl),
                          peak=max([abs(r) for _, r, _ in rate_tl if r is not None] or [0])),
                bal=dict(first=fb, lead=leadb, pre=preb, usable=bal_ok,
                         peak=max([abs(r) for _, r, _ in bal_tl if r is not None] or [0])),
                pools=len(viable), vtotal=pstats.get("vtotal"),
                tl5=[[x["t"], x["lv"], x["dir"],
                      round(x["cum15"], 2) if x["cum15"] is not None else None,
                      x["rt_ops"], x["spp"], x["flowpc"], x["npump"]] for x in tl5],
                tl_rate=[[t, round(r, 2) if r is not None else None, lv] for t, r, lv in rate_tl],
                tl_bal=[[t, round(r, 2) if r is not None else None, lv] for t, r, lv in bal_tl],
                ser=[[t, round(v, 2)] for t, v in ser],
            )
        except Exception as e:
            print("× %s %s" % (key, e))
            continue
        print("[%3d/%3d] %-16s %s | v4 %s(%s) | v5 %s(%s) | rate %s(%s) | bal %s(%s)" % (
            i, len(jobs), w, leak_t,
            hm(f4) if f4 else "—", res[key]["v4"]["lead"],
            hm(f5) if f5 else "—", lead5,
            hm(fr) if fr else "—", leadr,
            hm(fb) if fb else "—", leadb), flush=True)
        if i % 10 == 0:
            json.dump(res, open(res_path, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(res, open(res_path, "w", encoding="utf-8"), ensure_ascii=False)
    print("→ detectors.json（%d 条）" % len(res))


if __name__ == "__main__":
    main()
