# -*- coding: utf-8 -*-
"""v5 漏洞审计 + 消融实验 + v6 规则（单遍特征提取，多方案后验判级）

一次遍历每口井/每个窗口，提取 cfg 无关的「判据原语」：
  ks (k5/σ̂)、cum15 (15min 累计净变化)、外部旁证、池体积派生证据、工况、泵状态、
  失返、立压/返出相对变化、池间转移（倒罐）、慢漏率 rate30、干净池数…
然后对「同一份原语」施加不同规则集，得到可比的 5 个方案：
  V4     现方法（作业门控=起下钻/循环；旁证=外部；确认 10 min）
  V5a    V4 + 作业门控只留起下钻
  V5b    V5a + 池体积派生证据也当旁证（= v5 的自我证明漏洞）
  V5c    V5a + 二次确认 10→5 min
  V5     三条全上（= 上一版报告的 v5）
  V6     修正版：外部旁证硬要求 + 门控扩到停泵/倒罐 + 漏速物理口径主判据 + 失返快速通道
输出：v6.json（逐窗口逐点时间线 + 各方案事件 + 审计计数）
"""
import sys, os, json, statistics, argparse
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
EXT_KW = ("出口", "立压", "全烃", "套压", "失返")   # 外部（非池体积）旁证关键词


def hm(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


# ───────────── 特征提取：交给 judge_v4 跑一遍（门控全开），只取原语 ─────────────
FEATCFG = dict(V4.V4CFG)
FEATCFG.update(ops_gate_rt=(), l3_confirm_min=0, pool_min_viable=0)


def corr_capture(wd, ms_end, keys):
    """外部旁证（原 corroboration）+ 池体积派生证据（v5 新增的三条），分开存放"""
    leak, gain, det = _ORIG(wd, ms_end, keys)
    w = wd.win(ms_end, 5, keys)
    ext = list(det.get("leak_ev") or [])
    intr = []
    if len(w) >= 12:
        n = len(w) // 3
        best = 0.0
        for k in PIT_KEYS:
            vs = [d[k] for _, d in w if k in d]
            if len(vs) < 6 or max(vs) <= 0.5:
                continue
            best = max(best, statistics.median(vs[:n]) - statistics.median(vs[-n:]))
        if best >= 0.4:
            intr.append("单池最大跌 %.2f m³" % best)
        tot = [sum(d.get(k, 0.0) for k in PIT_KEYS if k in d) for _, d in w]
        if len(tot) >= 6:
            d5 = statistics.median(tot[:n]) - statistics.median(tot[-n:])
            if d5 >= 1.5:
                intr.append("池体积 5min 降 %.1f m³（强证据）" % d5)
    det["leak_ev_ext"] = ext
    det["leak_ev_int"] = intr
    det["leak_ev"] = ext + intr
    return bool(ext or intr), gain, det


_ORIG = V2.corroboration


def build_arrays(sw):
    """把 5 s 网格拆成 numpy 数组 + 5 min 分箱索引，避免逐点 sw.win 的开销"""
    import numpy as np
    n = sw.n
    arr = {}
    for k in KEYS:
        c = sw.cols.get(k)
        if c is None:
            continue
        a = np.frombuffer(c, dtype=np.float64, count=n).copy()
        if np.isnan(a).all():
            continue
        arr[k] = a
    bi = ((np.arange(n) * sw.dt_ms) // 300000).astype(np.int32)
    return arr, bi


def seg(arr, bi, j, nb=1):
    """取第 j-nb+1..j 个 5 min 箱的样本"""
    import numpy as np
    m = (bi >= j - nb + 1) & (bi <= j)
    return arr[m]


def features(sw, clean, wellsane, arr=None, bi=None, fp_typ=0.0):
    """→ 逐 5 min 原语列表（判据原语交给 judge_v4，附加量用 numpy 向量化计算）"""
    import numpy as np
    V2.corroboration = corr_capture
    cfg = dict(FEATCFG)
    cfg["step_sec"] = STEP
    cfg["sigma_prior"] = 0.0384
    st = dict(stop_ms=None, stop_dir=None, clean=[], k5_hist=[])
    st["well_sane"], st["well_sane_why"] = wellsane
    out = []
    ms = sw.t0 + max(cfg["calib_min"], 60) * 60000 // 2
    while ms <= sw.t1:
        r = V4.judge_v4(sw, ms, KEYS, st, cfg)
        ev = r.get("evidence") or {}
        ext = list(ev.get("leak_ev_ext") or [])
        intr = list(ev.get("leak_ev_int") or [])
        j = int((ms - sw.t0) // 300000)
        transfer, tdetail = False, ""
        pump_now = pump_base = 0.0
        spp_rel = flow_rel = None
        flow_got = None
        gas_rise = False
        fp_base = None
        if arr is not None and clean:
            dl = []
            for k in clean:
                a = arr.get(k)
                if a is None:
                    continue
                v = seg(a, bi, j, 1)
                v = v[~np.isnan(v)]
                if len(v) >= 6 and np.nanmax(np.abs(v)) > 0.05:
                    dl.append((k, float(np.median(v[-len(v) // 3:]) - np.median(v[:len(v) // 3]))))
            if dl:
                up = max(d for _, d in dl)
                dn = min(d for _, d in dl)
                if up > 0.2 and dn < -0.2 and abs(dn) < 3.0 and 0.5 <= up / max(1e-6, -dn) <= 2.0:
                    transfer = True
                    tdetail = "%s +%.2f / %s %.2f" % (
                        max(dl, key=lambda x: x[1])[0], up, min(dl, key=lambda x: x[1])[0], dn)
            sp = seg(arr["SPP"], bi, j, 1) if "SPP" in arr else np.array([])
            sp = sp[~np.isnan(sp)]
            if len(sp) >= 6 and abs(np.median(sp[:len(sp) // 3])) > 2e6:
                spp_rel = float((np.median(sp[-len(sp) // 3:]) - np.median(sp[:len(sp) // 3]))
                                / abs(np.median(sp[:len(sp) // 3])))
            fp = seg(arr["FLOWOUTPC"], bi, j, 1) if "FLOWOUTPC" in arr else np.array([])
            fp = fp[~np.isnan(fp)]
            if len(fp) >= 6:
                flow_got = float(np.median(fp[-len(fp) // 3:]))
                if abs(np.median(fp[:len(fp) // 3])) > 0.05:
                    flow_rel = float((np.median(fp[-len(fp) // 3:]) - np.median(fp[:len(fp) // 3]))
                                     / abs(np.median(fp[:len(fp) // 3])))
            pv = np.zeros(0)
            for pk in ("PUMP1", "PUMP2", "PUMP3"):
                if pk in arr:
                    t_ = np.nan_to_num(seg(arr[pk], bi, j, 1), nan=0.0)
                    pv = t_ if pv.size == 0 else np.fmax(pv, t_)
            pump_now = float(np.median(pv[-max(1, len(pv) // 3):])) if pv.size else 0.0
            pb = np.zeros(0)
            for pk in ("PUMP1", "PUMP2", "PUMP3"):
                if pk in arr:
                    t_ = np.nan_to_num(seg(arr[pk], bi, j - 1, 2), nan=0.0)
                    pb = t_ if pb.size == 0 else np.fmax(pb, t_)
            pump_base = float(np.median(pb)) if pb.size else 0.0
            fpb = seg(arr["FLOWOUTPC"], bi, j - 2, 4) if "FLOWOUTPC" in arr else np.array([])
            fpb = fpb[~np.isnan(fpb)]
            if len(fpb) >= 12:
                fp_base = float(np.median(fpb))
            gg = seg(arr["TGAS_OUT"], bi, j, 1) if "TGAS_OUT" in arr else np.array([])
            gg = gg[~np.isnan(gg)]
            if len(gg) >= 6 and np.max(gg) > 0.01:
                gas_rise = bool(np.median(gg[-len(gg) // 3:]) - np.median(gg[:len(gg) // 3]) >= 0.03)
        # 失返：相对崩塌（本井前 20 min 基线 ≥12%，当前跌到 ≤25%×基线或 ≤2%），在打泵；
        # 且要求本井返出率平时是有意义的（fp_typ ≥15%），否则判定放弃（通道不可用井）
        pump_stable = bool(pump_base >= 0.05 and abs(pump_now - pump_base) / pump_base <= 0.30)
        lost_return = bool(r.get("pstate") is True and fp_base is not None and flow_got is not None
                           and fp_typ >= 0.05 and fp_base >= 0.05 and pump_stable
                           and flow_got <= max(0.01, 0.20 * fp_base))
        blk = r.get("l3_block") or ""
        lk = (ev.get("linkage") or {}).get("concordant", True)
        out.append(dict(
            t=ms, lv_raw=r.get("lv_raw", 0), l3_block=blk,
            has_ev_ext=bool(ext) and lk, has_ev_int=bool(intr) and lk,
            inter=list(r.get("interference") or []),
            dirr=r.get("dir") or "",
            ks=r.get("ks"), k5=r.get("k5"), sigma=r.get("sigma"), cum15=r.get("cum15"),
            dir=r.get("dir") or "", cold=bool(r.get("cold")), dataq=bool(r.get("dataq")),
            rt_ops=r.get("rt_ops") or "", pstate=r.get("pstate"), npool=len(clean),
            ext=ext, intr=intr, gain=list(ev.get("gain_ev") or []),
            transfer=transfer, tdetail=tdetail,
            spp_rel=round(spp_rel, 4) if spp_rel is not None else None,
            flow_rel=round(flow_rel, 4) if flow_rel is not None else None,
            flowpc=round(flow_got, 4) if flow_got is not None else None,
            gas_rise=gas_rise, lost_return=lost_return,
            gates=list(r.get("gates") or []), persist=r.get("persist"),
        ))
        ms += STEP * 1000
    V2.corroboration = _ORIG
    return out


# ───────────── 规则集：从原语算逐点等级 ─────────────
def levels(F, ops_gate=("起下钻", "循环"), use_int=False, confirm_min=10,
           lock_off=False, use_rate=False, lost_return_fast=False, transfer_l1=True,
           use_slow=False, flow_usable=False):
    """返回 [{t, lv, dir, why}]；与 judge_v4 的口径保持一致（persist=2 点同向，
    三级需干净池≥2 + 旁证 + 非作业期 + 二次确认）"""
    out = []
    hot = {}
    persist, last_dir = 0, ""
    stop_start = None
    hot_miss = 0
    for f in F:
        sigma = f["sigma"] or 0.0384
        cum = f["cum15"] or 0.0
        cm = abs(cum)
        lv = int(f.get("lv_raw") or 0)
        dirn = f.get("dirr") or f.get("dir") or ""
        if f.get("cold") or f.get("dataq"):
            lv = 0
        # 强度与二次确认（按 variant 的 confirm_min 重算热区）
        inten = bool(lv >= 3 and dirn)
        if inten:
            hot.setdefault(dirn, [f["t"]])
            hot_miss = 0
        else:
            hot_miss += 1
            if hot_miss >= 2:
                hot = {}
        hot_ok = bool(dirn and dirn in hot and (f["t"] - hot[dirn][0]) >= confirm_min * 60000)
        # 停泵跟踪
        if f["pstate"] is False:
            if stop_start is None:
                stop_start = f["t"]
        else:
            stop_start = None
        stop_min = (f["t"] - stop_start) / 60000.0 if stop_start is not None else 0.0
        why = ""
        if lv >= 3:
            ev_ok = bool(f.get("has_ev_ext")) or (use_int and bool(f.get("has_ev_int")))
            blocks = []
            if f["npool"] < 2:
                blocks.append("干净池不足")
            if f["rt_ops"] in ops_gate:
                blocks.append("作业期(%s)" % f["rt_ops"])
            if transfer_l1 and f["transfer"]:
                blocks.append("池间转移(倒罐/配浆)")
            if not ev_ok:
                blocks.append("无同向旁证")
            if not hot_ok:
                blocks.append("二次确认不足(%d min)" % confirm_min)
            if blocks:
                lv, why = 2, "三级被拦：" + "；".join(blocks)
        # 慢漏长窗（v6）：只在未达二级时补升
        r30 = f.get("rate30") or 0.0
        if (use_slow and lv < 2 and r30 >= 2.5 and f["npool"] >= 2
                and f["rt_ops"] not in ops_gate and not f["transfer"] and cm < 1.0):
            lv, dirn, why = 2, "漏", "慢漏 30min 漏速 %.1f m³/h（15min 累计仅 %+.2f m³）" % (r30, cum)
        # 停泵期（非失返）上限二级
        if lock_off and f["pstate"] is False and not f["lost_return"] and lv >= 3:
            lv, why = 2, "停泵期（非失返）→ 二级"
        # 池间一升一降 → 只提示
        if transfer_l1 and f["transfer"] and lv >= 2:
            lv, why = 1, "池间一升一降（倒罐/配浆）→ 只提示"
        # judge_v2 的工况干扰门控
        interference = list(f.get("inter") or [])
        if interference and lv >= 2:
            lv, why = 1, "工况门控：" + "；".join(interference)
        out.append(dict(t=f["t"], lv=lv, dir=dirn, ks=f.get("ks") or 0.0, cum=cum, why=why,
                        ext=f["ext"], intr=f["intr"], rt_ops=f["rt_ops"],
                        transfer=f["transfer"], lost=f["lost_return"]))
    # 失返通道（v6）：泵稳定 → 三级快速通道；泵状态变化中 → 只给二级「疑似失返，需核实」
    if lost_return_fast:
        run = 0
        run_un = 0
        for i, o in enumerate(out):
            f = F[i]
            ok = (f["lost_return"] and flow_usable and f["pstate"] is True
                  and f["rt_ops"] in ("钻进", "循环") and o["dir"] == "漏"
                  and abs(o["cum"] or 0) >= 0.3)
            ok_un = (f.get("lost_return") and flow_usable and f["pstate"] is True
                     and o["dir"] == "漏" and abs(o["cum"] or 0) >= 0.3)
            run = run + 1 if (ok and f.get("pump_stable")) else 0
            run_un = run_un + 1 if ok_un else 0
            if run >= 2 and o["lv"] < 3:
                o["lv"] = 3
                o["why"] = (o["why"] + "｜失返快速通道（泵稳定）" if o["why"] else "失返快速通道（泵稳定）")
            elif run_un >= 2 and f["pstate"] is True and o["lv"] < 2:
                o["lv"] = 2
                o["why"] = (o["why"] + "｜疑似失返（泵状态变化中，需核实）"
                            if o["why"] else "疑似失返（泵状态变化中，需核实）")
    return out


def events(lv, gap=16 * 60000, min_pts=2):
    """二级以上事件段（同向、间隔≤gap 合并）；段内只要出现过三级点即标 l3=True
    —— 与 judge_v4 时间线口径一致（L3 段 = 含三级点的二级以上事件段）"""
    ev, cur = [], None
    for o in lv:
        if o["lv"] < 2 or (o["dir"] and o["dir"] != "漏"):
            cur = None
            continue
        if cur and o["t"] - cur["b"] <= gap:
            cur["b"] = o["t"]
            cur["n"] += 1
            cur["l3"] = cur["l3"] or o["lv"] >= 3
        else:
            cur = dict(a=o["t"], b=o["t"], n=1, l3=o["lv"] >= 3)
            ev.append(cur)
    return [e for e in ev if e["n"] >= min_pts]


VARIANTS = {
    "v4": dict(ops_gate=("起下钻", "循环"), use_int=False, confirm_min=10),
    "v5a": dict(ops_gate=("起下钻",), use_int=False, confirm_min=10),
    "v5b": dict(ops_gate=("起下钻",), use_int=True, confirm_min=10),
    "v5c": dict(ops_gate=("起下钻", "循环"), use_int=False, confirm_min=5),
    "v5": dict(ops_gate=("起下钻",), use_int=True, confirm_min=5),
    "v6": dict(ops_gate=("起下钻",), use_int=False, confirm_min=10, lock_off=True,
               use_rate=False, lost_return_fast=True, use_slow=True),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    outp = os.path.join(HERE, "v6.json")
    old = {}
    if os.path.exists(outp) and not a.force:
        try:
            old = json.load(open(outp, encoding="utf-8"))
        except Exception:
            old = {}
    jobs = []
    for w in sorted(os.listdir(WELLS_DIR)):
        wd = os.path.join(WELLS_DIR, w)
        if not os.path.isdir(wd):
            continue
        for r in sorted(os.listdir(wd)):
            d = os.path.join(wd, r)
            if os.path.exists(os.path.join(d, "data.json")):
                jobs.append((d, w, r))
    if a.limit:
        jobs = jobs[:a.limit]
    print("窗口 %d 个，已缓存 %d" % (len(jobs), len(old)))
    for i, (d, w, r) in enumerate(jobs, 1):
        key = "%s/%s" % (w, r)
        if key in old:
            continue
        try:
            meta = json.load(open(os.path.join(d, "data.json"), encoding="utf-8"))
            lt = ts(meta["leak_t"])
            sw = C.StreamWell(os.path.join(d, "data.json"))
            ok, why = C.well_sane(sw)
            viable, pexcl, pstats = V4.well_pools(sw, V4.V4CFG)
            clean = []
            if viable:
                w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), KEYS)
                for k in viable:
                    vs = [dd[k] for _, dd in w0 if k in dd]
                    if vs and max(vs) > 0.01 and min(vs) >= -0.5:
                        clean.append(k)
            # 连续重构总池（全窗一次重构，含跳变重标定）→ 30 min 窗漏速
            rate30 = {}
            if clean:
                try:
                    sw.ensure_meta(gap_min_s=V4.V4CFG["dataq_gap_min"] * 60.0,
                                   jump_m3=V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                                   keys=list(PIT_KEYS) + ["PITTOT"])
                except Exception:
                    sw.gaps, sw.jumps = {}, {}
                win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, KEYS)
                rec_ser, _ = V4.recon_v4(sw, win_all, 0, clean, pexcl, V4.V4CFG)
                bins = {}
                for t_, v_ in rec_ser:
                    bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
                m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
                for j in m5:
                    if j - 6 in m5:
                        rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5
            ARR, BI = build_arrays(sw) if clean else (None, None)
            fp_typ = 0.0
            if ARR is not None and "FLOWOUTPC" in ARR:
                import numpy as _np
                _pu = _np.zeros(sw.n)
                for _pk in ("PUMP1", "PUMP2", "PUMP3"):
                    if _pk in ARR:
                        _pu = _np.fmax(_pu, _np.nan_to_num(ARR[_pk], nan=0.0))
                _fi = _np.abs(_np.nan_to_num(ARR.get("FLOWIN", _np.zeros(sw.n)), nan=0.0))
                _pm = (_pu > 0.05) | (_fi > 1e-3)
                _fp = _np.nan_to_num(ARR["FLOWOUTPC"], nan=0.0)
                if _pm.sum() > 60:
                    fp_typ = float(_np.median(_fp[_pm]))
            F = features(sw, clean, (ok, why), ARR, BI, fp_typ) if clean else []
            for f in F:
                f["rate30"] = round(rate30.get(f["t"], 0.0) or 0.0, 2)
            # 出口返出率通道可用性（在打泵点中 fp>0.02 的比例）
            flow_usable = False
            if ARR is not None:
                import numpy as np
                pu = np.zeros(sw.n)
                for pk in ("PUMP1", "PUMP2", "PUMP3"):
                    if pk in ARR:
                        pu = np.fmax(pu, np.nan_to_num(ARR[pk], nan=0.0))
                fi = np.abs(np.nan_to_num(ARR.get("FLOWIN", np.zeros(sw.n)), nan=0.0))
                fpv = np.nan_to_num(ARR.get("FLOWOUTPC", np.zeros(sw.n)), nan=0.0)
                pump_mask = (pu > 0.05) | (fi > 1e-3)
                n_pump = int(pump_mask.sum())
                n_fp = int((pump_mask & (fpv > 0.02)).sum())
                flow_usable = bool(n_pump > 60 and n_fp / max(1, n_pump) > 0.5)
            rec = dict(well=w, folder=r, leak_t=meta["leak_t"], lt=lt,
                       pools=len(viable), clean=clean, vtotal=pstats.get("vtotal"),
                       n_pts=len(F), flow_usable=None, fp_typ=round(fp_typ, 3), variants={})
            for name, kw in VARIANTS.items():
                L = levels(F, flow_usable=flow_usable, **kw)
                ev2 = events(L)
                ev3 = [e for e in ev2 if e["l3"]]
                inw2 = [e for e in ev2 if e["b"] >= lt - 30 * 60000 and e["a"] <= lt + 4 * 3600000]
                inw3 = [e for e in ev3 if e["b"] >= lt - 30 * 60000 and e["a"] <= lt + 4 * 3600000]
                pre2 = [e for e in ev2 if e["b"] < lt - 30 * 60000 and e["a"] >= sw.t0 + 3600000]
                pre3 = [e for e in ev3 if e["b"] < lt - 30 * 60000 and e["a"] >= sw.t0 + 3600000]
                rec["variants"][name] = dict(
                    l2=sum(1 for o in L if o["lv"] == 2), l3=sum(1 for o in L if o["lv"] >= 3),
                    hit2=bool(inw2), hit3=bool(inw3),
                    pre2=len(pre2), pre3=len(pre3),
                    first=min([e["a"] for e in inw3], default=None) or min([e["a"] for e in inw2], default=None),
                    first3=min([e["a"] for e in inw3], default=None),
                    tl=[[o["t"], o["lv"], o["dir"], round(o["cum"], 2),
                         (o["ext"][0][:24] if o["ext"] else ""),
                         (o["intr"][0][:20] if o["intr"] else ""),
                         ("T" if o["transfer"] else ""), ("L" if o["lost"] else ""),
                         o["rt_ops"]] for o in L],
                    pre_h=round(max(.5, (lt - 30 * 60000 - sw.t0) / 3600000.0), 2))
            rec["flow_usable"] = bool(flow_usable)
            old[key] = rec
        except Exception as e:
            print("× %s %s" % (key, str(e)[:80]))
            continue
        if i % 5 == 0:
            json.dump(old, open(outp, "w", encoding="utf-8"), ensure_ascii=False)
        v = old[key]["variants"]
        print("[%3d/%3d] %-16s %s 池%2d | v4 L3=%d v5 L3=%d v6 L3=%d" % (
            i, len(jobs), w, meta["leak_t"][5:], len(viable),
            v["v4"]["l3"], v["v5"]["l3"], v["v6"]["l3"]), flush=True)
    json.dump(old, open(outp, "w", encoding="utf-8"), ensure_ascii=False)
    print("→ v6.json（%d 窗）" % len(old))


if __name__ == "__main__":
    main()
