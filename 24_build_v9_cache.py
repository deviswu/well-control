# -*- coding: utf-8 -*-
"""24_build_v9_cache.py —— 构建融合钻井力学前兆 + 地层/钻井液上下文 + 三工况的 v9 严格因果特征缓存

覆盖：
  - 140 历史正样本窗（wells/）
  - 20 纯正常钻进负样本井（neg_wells/）
  - 8 个近期未来盲测窗（2026-10-21 ~ 2026-12-04：7 个 new_wells/ + 边31-327 切片）
  - 边31-327 连续 152 h 实况流
并同步为 8 个未来盲测窗提取 v7 5 min 原语（v9_new_v7.pkl），供 v4/v6/v7_causal_fixed 同口径盲测对比。

输出：v9_cache.pkl、v9_new_v7.pkl
"""
import os
import sys
import json
import time
import pickle
import statistics
import importlib.util
from datetime import datetime, timedelta
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))

spec_v8 = importlib.util.spec_from_file_location("v8", os.path.join(HERE, "16_v8_physics.py"))
v8 = importlib.util.module_from_spec(spec_v8)
spec_v8.loader.exec_module(v8)

spec_ctx = importlib.util.spec_from_file_location("ctx", os.path.join(HERE, "20_fetch_well_context.py"))
ctx_mod = importlib.util.module_from_spec(spec_ctx)
spec_ctx.loader.exec_module(ctx_mod)

spec_p23 = importlib.util.spec_from_file_location("p23", os.path.join(HERE, "23_parse_material_and_fetch_new.py"))
p23 = importlib.util.module_from_spec(spec_p23)
spec_p23.loader.exec_module(p23)

spec_v84 = importlib.util.spec_from_file_location("v84c", os.path.join(HERE, "21_build_v84_cache.py"))
v84c = importlib.util.module_from_spec(spec_v84)
spec_v84.loader.exec_module(v84c)

OUT_CACHE = os.path.join(HERE, "v9_cache.pkl")
OUT_NEW_V7 = os.path.join(HERE, "v9_new_v7.pkl")


def extract_1min_v9(dj, well_name, key_name, lt_ms, ctx, geo_ctx, is_negative=False):
    """在 v8.4 1 min 因果特征基础上补充力学前兆（ROP突增/钻压降/扭矩异常/提排量/下钻速度）、
    停泵静置计时与因果地层/钻井液密度。"""
    base = v84c.extract_1min_v84(dj, well_name, key_name, lt_ms, ctx, is_negative=is_negative)
    if base is None:
        return None

    t0, dt_ms, n, raw_arr, vm_arr = v8._extract_raw_arrays(dj)
    spc = int(round(60000.0 / dt_ms))
    M = len(base["t"])

    def _ff(k):
        return v8._causal_ffill_simple(raw_arr[k], vm_arr[k]) if k in raw_arr else None

    dep_ff = _ff("DEPTH")
    bit_ff = _ff("BITDEP")
    wob_ff = _ff("WOB")
    trq_ff = _ff("TORQUE")
    fi_ff = _ff("FLOWIN")
    p_ffs = [_ff(pk) for pk in ("PUMP1", "PUMP2", "PUMP3") if pk in raw_arr]

    m_dep = np.full(M, np.nan)
    m_bit = np.full(M, np.nan)
    m_wob = np.full(M, np.nan)
    m_trq = np.full(M, np.nan)
    m_drv = np.zeros(M, dtype=np.float64)
    pos_fi_hist = []

    for m in range(M):
        s0 = m * spc + 1
        s1 = (m + 1) * spc + 1
        tail0 = max(0, s1 - 6)
        if dep_ff is not None:
            sl = dep_ff[tail0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size: m_dep[m] = float(np.median(sl))
        if bit_ff is not None:
            sl = bit_ff[tail0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size: m_bit[m] = float(np.median(sl))
        if wob_ff is not None:
            sl = wob_ff[s0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size: m_wob[m] = float(np.mean(np.abs(sl)))
        if trq_ff is not None:
            sl = trq_ff[s0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size: m_trq[m] = float(np.percentile(np.abs(sl), 90))

        q_in = np.nan
        if fi_ff is not None:
            sl = fi_ff[tail0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size:
                fi_raw = float(np.median(np.abs(sl)))
                if fi_raw > 1e-6:
                    pos_fi_hist.append(fi_raw)
                if len(pos_fi_hist) >= 3:
                    med_fi = float(np.median(pos_fi_hist[-300:]))
                    q_in = fi_raw if med_fi > 5.0 else (fi_raw * 1000.0 / 60.0 if med_fi > 0.15 else fi_raw * 1000.0)
                else:
                    q_in = fi_raw * 1000.0 if fi_raw <= 0.15 else (fi_raw * 1000.0 / 60.0 if fi_raw <= 5.0 else fi_raw)
        spm = 0.0
        for pf in p_ffs:
            sl = pf[tail0:s1]; sl = sl[np.isfinite(sl)]
            if sl.size:
                spm += float(np.median(np.maximum(0.0, sl)))
        m_drv[m] = q_in if (np.isfinite(q_in) and q_in > 2.0) else (spm if spm > 5.0 else 0.0)

    rop_surge = np.zeros(M, dtype=np.float64)
    wob_drop = np.zeros(M, dtype=np.float64)
    torque_anom = np.zeros(M, dtype=np.float64)
    flow_step_up = np.zeros(M, dtype=np.float64)
    trip_surge = np.zeros(M, dtype=np.float64)
    pump_off_dur = np.zeros(M, dtype=np.int16)
    bit_still_5m = np.zeros(M, dtype=bool)
    fluid_density = np.full(M, 1.20, dtype=np.float64)
    density_rise = np.zeros(M, dtype=np.float64)
    horizon_list = []

    drill_d5_hist = []
    drill_wob_hist = []
    drill_trq_hist = []
    poff_run = 0

    ps = base["pstate"]
    drill = base["drilling"]
    trip = base["tripping"]
    ts_arr = base["t"]

    for m in range(M):
        m5 = max(0, m - 5)
        ddep_5 = (m_dep[m] - m_dep[m5]) if (np.isfinite(m_dep[m]) and np.isfinite(m_dep[m5])) else 0.0
        dbit_5 = (m_bit[m] - m_bit[m5]) if (np.isfinite(m_bit[m]) and np.isfinite(m_bit[m5])) else 0.0
        dbit_1 = (m_bit[m] - m_bit[m - 1]) if (m > 0 and np.isfinite(m_bit[m]) and np.isfinite(m_bit[m - 1])) else 0.0

        bit_still_5m[m] = (abs(dbit_5) < 0.5)
        if ps[m] == 0:
            poff_run += 1
        else:
            poff_run = 0
        pump_off_dur[m] = poff_run

        if drill[m]:
            if len(drill_d5_hist) >= 6 and ddep_5 > 0:
                med_d5 = max(0.05, float(np.median(drill_d5_hist[-60:])))
                rop_surge[m] = min(5.0, max(0.0, ddep_5 / med_d5 - 1.0))
            if 0.0 <= ddep_5 <= 8.0:
                drill_d5_hist.append(ddep_5)

            if np.isfinite(m_wob[m]):
                w5 = float(np.nanmean(m_wob[max(0, m - 4):m + 1]))
                if len(drill_wob_hist) >= 6:
                    mw = float(np.median(drill_wob_hist[-60:]))
                    if mw > 1000.0:
                        wob_drop[m] = min(1.0, max(0.0, (mw - w5) / mw))
                drill_wob_hist.append(w5)

            if np.isfinite(m_trq[m]):
                t5 = float(np.nanmax(m_trq[max(0, m - 4):m + 1]))
                if len(drill_trq_hist) >= 6:
                    mt = max(1.0, float(np.median(drill_trq_hist[-60:])))
                    torque_anom[m] = min(3.0, max(0.0, (t5 - mt) / mt))
                drill_trq_hist.append(float(m_trq[m]))

        if ps[m] == 1 and m >= 10:
            prev_ds = m_drv[max(0, m - 30):m - 4]
            prev_pos = prev_ds[prev_ds > 2.0]
            if prev_pos.size >= 3 and m_drv[m] > 2.0:
                base_d = float(np.min(prev_pos))
                if (m_drv[m] - base_d) / base_d >= 0.12:
                    flow_step_up[m] = 1.0

        if trip[m] and 0.0 < dbit_1 <= 30.0:
            trip_surge[m] = dbit_1

        d_str = datetime.fromtimestamp(int(ts_arr[m]) / 1000.0).strftime("%Y-%m-%d")
        dep_v = float(m_dep[m]) if np.isfinite(m_dep[m]) else None
        den, drise, hz = p23.lookup_geo_fluid(geo_ctx, dep_v, d_str)
        fluid_density[m] = den
        density_rise[m] = drise
        horizon_list.append(hz)

    # 窗口主层位（取最后一个非“其他”的因果层位，若无则“其他”）
    non_other = [h for h in horizon_list if h != "其他"]
    base["horizon_norm"] = non_other[-1] if non_other else "其他"
    base["horizon_arr"] = horizon_list
    base["rop_surge"] = rop_surge
    base["wob_drop"] = wob_drop
    base["torque_anom"] = torque_anom
    base["flow_step_up"] = flow_step_up
    base["trip_surge"] = trip_surge
    base["pump_off_dur"] = pump_off_dur
    base["bit_still_5m"] = bit_still_5m
    base["fluid_density"] = fluid_density
    base["density_rise"] = density_rise
    return base


def slice_bian_future_window():
    """从 case_bian31327/data.json 切片出 Excel 2026-10-21 07:30 前 8 h ~ 后 4 h 盲测窗并落盘临时 data.json。"""
    src = json.load(open(os.path.join(HERE, "case_bian31327", "data.json"), encoding="utf-8"))
    lt_str = "2026-10-21 07:30"
    lt_dt = datetime.strptime(lt_str, "%Y-%m-%d %H:%M")
    t0_ms = int((lt_dt - timedelta(hours=8)).timestamp() * 1000)
    t1_ms = int((lt_dt + timedelta(hours=4)).timestamp() * 1000)
    g0, step, n = map(int, src["grid"])
    i0 = max(0, (t0_ms - g0) // step)
    i1 = min(n, (t1_ms - g0) // step + 1)
    new_data = {k: col[i0:i1] for k, col in src["data"].items()}
    new_t0 = g0 + i0 * step
    wdir = os.path.join(HERE, "new_wells", "边31-327", "20261020_2330")
    os.makedirs(wdir, exist_ok=True)
    out_p = os.path.join(wdir, "data.json")
    json.dump(dict(
        well="边31-327", wellId="LH00034320",
        start=datetime.fromtimestamp(new_t0 / 1000).strftime("%Y-%m-%d %H:%M"),
        end=datetime.fromtimestamp((new_t0 + (i1 - i0 - 1) * step) / 1000).strftime("%Y-%m-%d %H:%M"),
        leak_t=lt_str, is_future=True,
        grid=[new_t0, step, i1 - i0], data=new_data,
    ), open(out_p, "w", encoding="utf-8"), ensure_ascii=False)
    return dict(well="边31-327", wellId="LH00034320", leak_t=lt_str, folder="20261020_2330", path=out_p)


def extract_v7_for_new(future_list):
    """为 8 个新增未来盲测窗提取与 07_build_feats.py 同口径的 v7 5 min 原语，供同口径对比。"""
    spec_m6 = importlib.util.spec_from_file_location("v6mod", os.path.join(HERE, "09_v6.py"))
    m6 = importlib.util.module_from_spec(spec_m6)
    spec_m6.loader.exec_module(m6)
    spec_ev = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
    ev = importlib.util.module_from_spec(spec_ev)
    spec_ev.loader.exec_module(ev)

    out = []
    for item in future_list:
        dp = item["path"]
        dj = json.load(open(dp, encoding="utf-8"))
        lt = int(datetime.strptime(item["leak_t"], "%Y-%m-%d %H:%M").timestamp() * 1000)
        sw = m6.C.StreamWell(dp)
        ok, why = m6.C.well_sane(sw)
        viable, pexcl, pstats = m6.V4.well_pools(sw, m6.V4.V4CFG)
        clean = []
        if viable:
            w0 = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000), m6.KEYS)
            for k in viable:
                vs = [dd[k] for _, dd in w0 if k in dd]
                if vs and max(vs) > 0.01 and min(vs) >= -0.5:
                    clean.append(k)
        rate30 = {}
        if clean:
            try:
                sw.ensure_meta(gap_min_s=m6.V4.V4CFG["dataq_gap_min"] * 60.0,
                               jump_m3=m6.V4.V4CFG["rebase_jump_m3"], jump_gap_s=60.0,
                               keys=list(m6.PIT_KEYS) + ["PITTOT"])
            except Exception:
                sw.gaps, sw.jumps = {}, {}
            win_all = sw.win(sw.t1, int((sw.t1 - sw.t0) / 60000) + 1, m6.KEYS)
            rec_ser, _ = m6.V4.recon_v4(sw, win_all, 0, clean, pexcl, m6.V4.V4CFG)
            bins = {}
            for t_, v_ in rec_ser:
                bins.setdefault((t_ - sw.t0) // 300000, []).append(v_)
            m5 = {j: statistics.fmean(vs) for j, vs in bins.items()}
            for j in m5:
                if j - 6 in m5:
                    rate30[sw.t0 + j * 300000] = -(m5[j] - m5[j - 6]) / 0.5
        ARR, BI = m6.build_arrays(sw) if clean else (None, None)
        flow_usable, fp_typ = False, 0.0
        if ARR is not None:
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
            if n_pump > 0:
                fp_typ = float(np.median(fpv[pump_mask]))
        F = m6.features(sw, clean, (ok, why), ARR, BI, fp_typ) if clean else []
        pts = []
        for f in F:
            ps = f.get("pstate")
            pts.append(dict(
                t=f["t"], lv_raw=int(f.get("lv_raw") or 0),
                ks=f.get("ks"), k5=f.get("k5"), sigma=f.get("sigma"),
                cum=f.get("cum15") or 0.0, dir=f.get("dirr") or "",
                cold=bool(f.get("cold")), dataq=bool(f.get("dataq")),
                rt_ops=f.get("rt_ops") or "",
                pstate=(1 if ps is True else (0 if ps is False else 2)),
                npool=int(f.get("npool") or 0), transfer=bool(f.get("transfer")),
                lost=bool(f.get("lost_return")), rate30=round(rate30.get(f["t"], 0.0) or 0.0, 2),
                ev_ext=bool(f.get("has_ev_ext")), ev_int=bool(f.get("has_ev_int")),
                gain=bool(f.get("gain")), flowpc=f.get("flowpc"),
                flow_rel=f.get("flow_rel"), spp_rel=f.get("spp_rel"),
                gas=bool(f.get("gas_rise")), persist=int(f.get("persist") or 0),
                n_inter=len(f.get("inter") or []),
            ))
        out.append(dict(
            key=f"{item['well']}/{item['folder']}", well=item["well"], leak_t=item["leak_t"],
            lt=lt, n_pool=len(clean), vtotal=pstats.get("vtotal"),
            flow_usable=flow_usable, fp_typ=round(fp_typ, 3),
            t0=sw.t0, pts=pts,
        ))
    ev.add_derived(out)
    return out


def main():
    ctx_map = json.load(open(os.path.join(HERE, "well_context.json"), encoding="utf-8"))
    geo_map = json.load(open(os.path.join(HERE, "well_geo_fluid.json"), encoding="utf-8"))
    f7 = json.load(open(os.path.join(HERE, "feats7.json"), encoding="utf-8"))
    neg_meta = json.load(open(os.path.join(HERE, "neg_fetch_meta.json"), encoding="utf-8"))
    new_meta = json.load(open(os.path.join(HERE, "new_test_manifest.json"), encoding="utf-8"))

    bian_item = slice_bian_future_window()
    future_list = [bian_item] + new_meta

    usable_keys = sorted(k for k, c in f7["cases"].items() if c["rows"] and c["n_pool"] >= 2)
    t_start = time.time()

    pos_cases = []
    print(f"构建 140 正样本 v9 特征...", flush=True)
    for i, key in enumerate(usable_keys, 1):
        w, fld = key.split("/")
        dj = json.load(open(os.path.join(HERE, "wells", w, fld, "data.json"), encoding="utf-8"))
        lt = f7["cases"][key]["lt"]
        it = extract_1min_v9(dj, w, key, lt, ctx_map.get(w, {}), geo_map.get(w, {}), is_negative=False)
        if it is not None:
            pos_cases.append(it)
        if i % 35 == 0 or i == len(usable_keys):
            print(f"  pos {i}/{len(usable_keys)} ({time.time() - t_start:.1f}s)", flush=True)

    neg_cases = []
    print(f"构建 20 负样本 v9 特征...", flush=True)
    for m in neg_meta:
        w = m["well"]
        dj = json.load(open(m["path"], encoding="utf-8"))
        end_ms = int(dj["grid"][0]) + (int(dj["grid"][2]) - 1) * int(dj["grid"][1])
        it = extract_1min_v9(dj, w, f"{w}/{m['date']}", end_ms, ctx_map.get(w, {}), geo_map.get(w, {}), is_negative=True)
        if it is not None:
            neg_cases.append(it)
    print(f"  neg {len(neg_cases)}/{len(neg_meta)} ({time.time() - t_start:.1f}s)", flush=True)

    future_cases = []
    print(f"构建 {len(future_list)} 个新增未来盲测窗 v9 特征...", flush=True)
    for item in future_list:
        w = item["well"]
        dj = json.load(open(item["path"], encoding="utf-8"))
        lt = int(datetime.strptime(item["leak_t"], "%Y-%m-%d %H:%M").timestamp() * 1000)
        it = extract_1min_v9(dj, w, f"{w}/{item['folder']}", lt, ctx_map.get(w, {}), geo_map.get(w, {}), is_negative=False)
        if it is not None:
            future_cases.append(it)
    print(f"  future {len(future_cases)}/{len(future_list)} ({time.time() - t_start:.1f}s)", flush=True)

    live_dj = json.load(open(os.path.join(HERE, "case_bian31327", "data.json"), encoding="utf-8"))
    live_lt = int(datetime.strptime(live_dj["leak_t"], "%Y-%m-%d %H:%M").timestamp() * 1000)
    live_item = extract_1min_v9(live_dj, "边31-327", "边31-327/live", live_lt,
                                ctx_map.get("边31-327", {}), geo_map.get("边31-327", {}), is_negative=False)
    print(f"  live 边31-327 完成 ({time.time() - t_start:.1f}s)", flush=True)

    pickle.dump(dict(pos=pos_cases, neg=neg_cases, future=future_cases, live=live_item),
                open(OUT_CACHE, "wb"), protocol=pickle.HIGHEST_PROTOCOL)
    print(f"→ 已保存 {OUT_CACHE}")

    new_v7 = extract_v7_for_new(future_list)
    pickle.dump(new_v7, open(OUT_NEW_V7, "wb"), protocol=pickle.HIGHEST_PROTOCOL)
    print(f"→ 已保存 {OUT_NEW_V7} ({len(new_v7)} 个盲测窗)")


if __name__ == "__main__":
    main()
