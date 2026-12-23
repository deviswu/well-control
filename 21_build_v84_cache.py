# -*- coding: utf-8 -*-
"""21_build_v84_cache.py —— 构建集成真实井眼几何 + 多池一致性 + 非泄漏计划工况的 1 min 因果缓存

提取对象：140 正样本可判读窗 + 20 纯正常钻进负样本井 + 边31-327 连续 152 h 实况。
严格因果（时刻 m 仅用 <= m 数据）：
  - dV_raw      : 交集增量未补偿变化量
  - dV_exact    : 按真实钻头/井眼尺寸 alpha_hole(DEPTH) 补偿钻进新井眼 + 起下钻钢排代
  - dV_fixed30  : 固定 0.030 m³/m 补偿（消融对照）
  - dV_naive    : 朴素 -0.0067 * dBIT（v4/v7 旧口径对照）
  - pool_agree  : 5 min 公共干净池同向跌落一致性 [0, 1]（多池同跌趋近 1，一升一降为 0）
  - ops_flag    : 0=正常, 1=计划地面作业(固井/下套管/配浆等), 2=计划承压/试压（零标签泄漏）

输出：v84_cache.pkl
"""
import os
import sys
import json
import time
import pickle
import importlib.util
from datetime import datetime
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))

spec_v8 = importlib.util.spec_from_file_location("v8", os.path.join(HERE, "16_v8_physics.py"))
v8 = importlib.util.module_from_spec(spec_v8)
spec_v8.loader.exec_module(v8)

spec_ctx = importlib.util.spec_from_file_location("ctx", os.path.join(HERE, "20_fetch_well_context.py"))
ctx_mod = importlib.util.module_from_spec(spec_ctx)
spec_ctx.loader.exec_module(ctx_mod)

OUT_CACHE = os.path.join(HERE, "v84_cache.pkl")


def extract_1min_v84(dj, well_name, key_name, lt_ms, ctx, is_negative=False):
    """在 16_v8_physics 严格因果预处理基础上，补充真实井径补偿、pool_agree 与 ops_flag。"""
    t0, dt_ms, n, raw_arr, vm_arr = v8._extract_raw_arrays(dj)
    dt_s = dt_ms / 1000.0
    spc = int(round(60000.0 / dt_ms))
    M = (n - 1) // spc
    if M < 30:
        return None

    pit_rebased = {}
    pit_unval_s = {}
    for k in v8.PIT_KEYS:
        if k in raw_arr:
            rb, uv = v8._causal_ffill_and_rebase(raw_arr[k], vm_arr[k], dt_s)
            pit_rebased[k] = rb
            pit_unval_s[k] = uv

    eng = {}
    for k in ("FLOWIN", "FLOWOUTPC", "SPP", "DEPTH", "BITDEP",
              "PUMP1", "PUMP2", "PUMP3", "STROKESUM", "WOB", "ROP"):
        if k in raw_arr:
            eng[k] = v8._causal_ffill_simple(raw_arr[k], vm_arr[k])

    present_pits = sorted(pit_rebased.keys())
    npits = len(present_pits)
    m_cov = np.zeros((npits, M), dtype=np.float64)
    m_min = np.full((npits, M), np.nan, dtype=np.float64)
    m_max = np.full((npits, M), np.nan, dtype=np.float64)
    m_nz = np.zeros((npits, M), dtype=np.float64)
    m_gapbad = np.zeros((npits, M), dtype=bool)
    m_pend = np.full((npits, M), np.nan, dtype=np.float64)

    for pi, k in enumerate(present_pits):
        ra = raw_arr[k]
        vm = vm_arr[k]
        rb = pit_rebased[k]
        uv = pit_unval_s[k]
        for m in range(M):
            s0 = m * spc + 1
            s1 = (m + 1) * spc + 1
            sl_vm = vm[s0:s1]
            m_cov[pi, m] = float(sl_vm.mean())
            if sl_vm.any():
                vals = ra[s0:s1][sl_vm]
                m_min[pi, m] = float(vals.min())
                m_max[pi, m] = float(vals.max())
                if len(vals) >= 2:
                    m_nz[pi, m] = float(np.median(np.abs(np.diff(vals)))) / dt_s
            tail = rb[max(0, s1 - 6):s1]
            fin = tail[np.isfinite(tail)]
            if fin.size > 0:
                m_pend[pi, m] = float(np.median(fin))
            uv_win = uv[max(0, s0 - 1):s1]
            m_gapbad[pi, m] = bool((uv_win >= 120.0).any())

    def _seg(k, s_lo, s_hi):
        a = eng.get(k)
        if a is None:
            return np.empty(0)
        sl = a[max(0, s_lo):s_hi]
        return sl[np.isfinite(sl)]

    m_fi = np.full(M, np.nan)
    m_fp = np.full(M, np.nan)
    m_spp = np.full(M, np.nan)
    m_spm = np.full(M, np.nan)
    m_pmax = np.full(M, np.nan)
    m_dep = np.full(M, np.nan)
    m_bit = np.full(M, np.nan)
    m_wob = np.full(M, np.nan)
    m_rop = np.full(M, np.nan)
    m_stro = np.full(M, np.nan)

    for m in range(M):
        s0 = m * spc + 1
        s1 = (m + 1) * spc + 1
        tail0 = max(0, s1 - 6)
        v = _seg("FLOWIN", tail0, s1)
        if v.size:
            m_fi[m] = float(np.median(np.abs(v)))
        v = _seg("FLOWOUTPC", tail0, s1)
        if v.size:
            m_fp[m] = float(np.median(v))
        v = _seg("SPP", tail0, s1)
        if v.size:
            m_spp[m] = float(np.median(v))
        p_vals = []
        spm_sum = 0.0
        has_p = False
        for pk in ("PUMP1", "PUMP2", "PUMP3"):
            vp = _seg(pk, tail0, s1)
            if vp.size:
                has_p = True
                mp = float(np.median(np.maximum(0.0, vp)))
                p_vals.append(mp)
                spm_sum += mp
        if has_p:
            m_spm[m] = spm_sum
            m_pmax[m] = max(p_vals)
        v = _seg("DEPTH", tail0, s1)
        if v.size:
            m_dep[m] = float(np.median(v))
        v = _seg("BITDEP", tail0, s1)
        if v.size:
            m_bit[m] = float(np.median(v))
        v = _seg("WOB", s0, s1)
        if v.size:
            m_wob[m] = float(np.mean(np.abs(v)))
        v = _seg("ROP", s0, s1)
        if v.size:
            m_rop[m] = float(np.max(v))
        v = _seg("STROKESUM", s0, s1)
        if v.size:
            m_stro[m] = float(v[-1])

    ts_arr = np.array([t0 + (m + 1) * 60000 for m in range(M)], dtype=np.int64)
    ops_flag = np.array(ctx_mod.build_ops_mask(ctx, ts_arr), dtype=np.int8)

    dV_raw = np.zeros(M, dtype=np.float64)
    dV_exact = np.zeros(M, dtype=np.float64)
    dV_fixed30 = np.zeros(M, dtype=np.float64)
    dV_naive = np.zeros(M, dtype=np.float64)
    hole_mm = np.full(M, 215.9, dtype=np.float64)
    pool_agree = np.zeros(M, dtype=np.float64)

    r_flow = np.full(M, np.nan, dtype=np.float64)
    r_spp = np.full(M, np.nan, dtype=np.float64)
    ev_lost = np.zeros(M, dtype=bool)
    pstate_arr = np.zeros(M, dtype=np.int8)
    pump_stable_arr = np.zeros(M, dtype=bool)
    pump_trans_arr = np.zeros(M, dtype=bool)
    tripping_arr = np.zeros(M, dtype=bool)
    drilling_arr = np.zeros(M, dtype=bool)
    transfer_arr = np.zeros(M, dtype=bool)
    dataq_arr = np.zeros(M, dtype=bool)
    flow_usable_arr = np.zeros(M, dtype=bool)
    n_clean_arr = np.zeros(M, dtype=np.int16)

    clean_sets = []
    pos_fi_hist = []
    drive_hist = []
    pump_minutes = 0
    fp_ok_minutes = 0
    fp_vals_hist = []
    base_buf = []
    last_pstate = None
    trans_countdown = 0
    sf_pre = 0.0

    for m in range(M):
        w0 = max(0, m - 59)
        g0 = max(0, m - 14)

        Cm = set()
        for pi in range(npits):
            if float(m_cov[pi, w0:m + 1].mean()) < 0.50:
                continue
            mins_w = m_min[pi, w0:m + 1]
            maxs_w = m_max[pi, w0:m + 1]
            fin_min = mins_w[np.isfinite(mins_w)]
            fin_max = maxs_w[np.isfinite(maxs_w)]
            if fin_min.size == 0:
                continue
            mn, mx = float(fin_min.min()), float(fin_max.max())
            if mx <= 0.5 or mn < -0.5 or (mx - mn) > 200.0:
                continue
            if float(np.median(m_nz[pi, w0:m + 1])) > 0.5:
                continue
            if m_gapbad[pi, g0:m + 1].any():
                continue
            if np.isfinite(m_pend[pi, m]):
                Cm.add(pi)

        clean_sets.append(Cm)
        n_clean_arr[m] = len(Cm)

        if m > 0:
            Im = clean_sets[m - 1] & Cm
            if len(Im) >= 2:
                dV_raw[m] = sum(m_pend[pi, m] - m_pend[pi, m - 1] for pi in Im)
            else:
                dataq_arr[m] = True
        else:
            dataq_arr[m] = True

        # 5 min 公共池同向跌落一致性 pool_agree & 倒罐 transfer
        if m >= 5:
            I5 = clean_sets[m - 5] & Cm
            if len(I5) >= 2:
                ups = downs = 0.0
                n_dn = n_up = 0
                for pi in I5:
                    dd = m_pend[pi, m] - m_pend[pi, m - 5]
                    if dd > 0.05:
                        ups += dd
                    elif dd < -0.05:
                        downs += dd
                    if dd < -0.03:
                        n_dn += 1
                    elif dd > 0.03:
                        n_up += 1
                pool_agree[m] = max(0.0, (n_dn - n_up) / float(len(I5)))
                gross = min(ups, -downs)
                if ups > 0.25 and (-downs) > 0.25 and abs(ups + downs) < 0.5 * gross and abs(ups + downs) < 1.5:
                    transfer_arr[m] = True

        # FLOWIN 归一化与泵状态
        fi_raw = m_fi[m]
        if np.isfinite(fi_raw) and fi_raw > 1e-6:
            pos_fi_hist.append(fi_raw)
        q_in = np.nan
        if len(pos_fi_hist) >= 3:
            med_fi = float(np.median(pos_fi_hist[-300:]))
            if np.isfinite(fi_raw):
                if med_fi > 5.0:
                    q_in = fi_raw
                elif med_fi > 0.15:
                    q_in = fi_raw * 1000.0 / 60.0
                else:
                    q_in = fi_raw * 1000.0
        elif np.isfinite(fi_raw):
            q_in = fi_raw * 1000.0 if fi_raw <= 0.15 else (fi_raw * 1000.0 / 60.0 if fi_raw <= 5.0 else fi_raw)

        spm, pmax = m_spm[m], m_pmax[m]
        stro_rate = (m_stro[m] - m_stro[m - 5]) / 5.0 if (m >= 5 and np.isfinite(m_stro[m]) and np.isfinite(m_stro[m - 5])) else 0.0
        has_stro = np.isfinite(m_stro[m]) and m >= 5 and np.isfinite(m_stro[m - 5])
        if has_stro and stro_rate <= 0.2:
            ps = 0
        elif (np.isfinite(pmax) and pmax > 0.05) or (np.isfinite(spm) and spm > 5.0) or (np.isfinite(q_in) and q_in > 2.0) or (has_stro and stro_rate > 1.0):
            ps = 1
        else:
            ps = 0
        pstate_arr[m] = ps

        drv = q_in if (np.isfinite(q_in) and q_in > 2.0) else (spm if np.isfinite(spm) and spm > 5.0 else 0.0)
        drive_hist.append(drv)
        if last_pstate is not None and ps != last_pstate:
            trans_countdown = 4
        elif m >= 1 and ps == 1 and drive_hist[-2] > 1e-6 and abs(drv - drive_hist[-2]) / drive_hist[-2] > 0.15:
            trans_countdown = max(trans_countdown, 3)
        elif trans_countdown > 0:
            trans_countdown -= 1
        last_pstate = ps
        pump_trans_arr[m] = (trans_countdown > 0)

        if m >= 4 and (pstate_arr[m - 4:m + 1] == 1).all():
            ds = np.array(drive_hist[-5:], dtype=np.float64)
            med_d = float(np.median(ds))
            if med_d > 0 and (ds.max() - ds.min()) / med_d <= 0.12:
                pump_stable_arr[m] = True

        fp = m_fp[m]
        if ps == 1 and np.isfinite(fp):
            pump_minutes += 1
            if fp > 0.02:
                fp_ok_minutes += 1
            fp_vals_hist.append(fp)
        if pump_minutes >= 10 and (fp_ok_minutes / pump_minutes) > 0.50 and float(np.median(fp_vals_hist[-200:])) > 0.05:
            flow_usable_arr[m] = True

        # 钻进 / 起下钻 & 真实井眼容积补偿
        m5 = max(0, m - 5)
        ddep_5 = (m_dep[m] - m_dep[m5]) if (np.isfinite(m_dep[m]) and np.isfinite(m_dep[m5])) else 0.0
        dbit_5 = (m_bit[m] - m_bit[m5]) if (np.isfinite(m_bit[m]) and np.isfinite(m_bit[m5])) else 0.0
        wob_5 = float(np.nanmean(m_wob[max(0, m - 4):m + 1])) if np.isfinite(m_wob[max(0, m - 4):m + 1]).any() else 0.0
        rop_5 = float(np.nanmax(m_rop[max(0, m - 4):m + 1])) if np.isfinite(m_rop[max(0, m - 4):m + 1]).any() else 0.0
        is_drill = bool(ps == 1 and (wob_5 > 5000.0 or rop_5 > 5e-4 or ddep_5 > 0.05))
        is_trip = bool((abs(dbit_5) / max(1, m - m5) > 0.5) and not is_drill)
        drilling_arr[m] = is_drill
        tripping_arr[m] = is_trip

        ddep_1 = (m_dep[m] - m_dep[m - 1]) if (m > 0 and np.isfinite(m_dep[m]) and np.isfinite(m_dep[m - 1])) else 0.0
        dbit_1 = (m_bit[m] - m_bit[m - 1]) if (m > 0 and np.isfinite(m_bit[m]) and np.isfinite(m_bit[m - 1])) else 0.0
        off_bot = (m_dep[m] - m_bit[m]) if (np.isfinite(m_dep[m]) and np.isfinite(m_bit[m])) else 999.0
        d_mm = ctx_mod.lookup_hole_size_mm(ctx, float(m_dep[m]) if np.isfinite(m_dep[m]) else None)
        hole_mm[m] = d_mm
        alpha_ex = ctx_mod.hole_alpha_m3_per_m(d_mm)

        if not dataq_arr[m]:
            dbit_clip = float(np.clip(dbit_1, -30.0, 30.0)) if abs(dbit_1) >= 0.02 else 0.0
            dV_naive[m] = dV_raw[m] - 0.0067 * dbit_clip
            if is_drill and off_bot <= 5.0 and 0.0 < ddep_1 <= 2.0:
                dV_exact[m] = dV_raw[m] + alpha_ex * ddep_1
                dV_fixed30[m] = dV_raw[m] + 0.030 * ddep_1
            elif abs(dbit_1) >= 0.05 and abs(dbit_1) <= 30.0:
                dV_exact[m] = dV_raw[m] - 0.0067 * dbit_1
                dV_fixed30[m] = dV_raw[m] - 0.0067 * dbit_1
            else:
                dV_exact[m] = dV_raw[m]
                dV_fixed30[m] = dV_raw[m]

        # 冻结异常的泵条件化水力残差
        spp_v = m_spp[m]
        if pump_stable_arr[m] and not pump_trans_arr[m] and drv > 0:
            cand = [b for b in base_buf if m - 180 <= b[0] <= m - 10]
            if len(cand) < 6:
                cand = [b for b in base_buf if b[0] <= m - 5]
            matched = [b for b in cand if abs(b[1] - drv) / max(1e-6, drv) <= 0.15]

            if flow_usable_arr[m] and np.isfinite(fp):
                f_hat = None
                mf = [b[2] for b in matched if np.isfinite(b[2]) and b[2] > 0.02]
                if len(mf) >= 6:
                    f_hat = float(np.median(mf))
                else:
                    gf = [b[2] / b[1] for b in cand if np.isfinite(b[2]) and b[2] > 0.02 and b[1] > 0]
                    if len(gf) >= 6:
                        f_hat = float(np.median(gf)) * drv
                if f_hat is not None and f_hat >= 0.08:
                    r_flow[m] = (fp - f_hat) / f_hat
                    if fp <= max(0.02, 0.20 * f_hat):
                        ev_lost[m] = True

            if np.isfinite(spp_v):
                p_hat = None
                mp = [b[3] for b in matched if np.isfinite(b[3]) and b[3] >= 2e6]
                if len(mp) >= 6:
                    p_hat = float(np.median(mp))
                else:
                    gp = [b[3] / (b[1] ** 1.8) for b in cand if np.isfinite(b[3]) and b[3] >= 2e6 and b[1] > 0]
                    if len(gp) >= 6:
                        p_hat = float(np.median(gp)) * (drv ** 1.8)
                if p_hat is not None and p_hat >= 2e6:
                    r_spp[m] = (spp_v - p_hat) / p_hat

            anom_now = (sf_pre > 0.5) or (np.isfinite(r_flow[m]) and r_flow[m] < -0.08) or (np.isfinite(r_spp[m]) and r_spp[m] < -0.06) or ev_lost[m]
            if not anom_now and (np.isfinite(fp) or np.isfinite(spp_v)):
                base_buf.append((m, drv, fp, spp_v))

        if not dataq_arr[m] and not transfer_arr[m] and not tripping_arr[m] and not pump_trans_arr[m]:
            sf_pre = max(0.0, min(15.0, sf_pre + (-float(np.clip(dV_exact[m], -1.2, 1.2)) - 0.05)))
        else:
            sf_pre *= 0.96

    def _roll_sums(dv):
        cs = np.concatenate([[0.0], np.cumsum(dv)])
        c10 = cs[1:] - cs[np.maximum(0, np.arange(M) - 9)]
        c15 = cs[1:] - cs[np.maximum(0, np.arange(M) - 14)]
        c30 = cs[1:] - cs[np.maximum(0, np.arange(M) - 29)]
        r30 = np.where(np.arange(M) >= 29, -c30 / 0.5, 0.0)
        return c10, c15, r30

    c10_ex, c15_ex, r30_ex = _roll_sums(dV_exact)
    c10_fx, c15_fx, r30_fx = _roll_sums(dV_fixed30)
    c10_nv, c15_nv, r30_nv = _roll_sums(dV_naive)

    return dict(
        key=key_name,
        well=well_name,
        lt=lt_ms,
        t0=t0,
        t=ts_arr,
        is_negative=is_negative,
        dV_raw=dV_raw,
        dV_exact=dV_exact,
        dV_fixed30=dV_fixed30,
        dV_naive=dV_naive,
        cum10_ex=c10_ex, cum15_ex=c15_ex, rate30_ex=r30_ex,
        cum10_fx=c10_fx, cum15_fx=c15_fx, rate30_fx=r30_fx,
        cum10_nv=c10_nv, cum15_nv=c15_nv, rate30_nv=r30_nv,
        hole_mm=hole_mm,
        pool_agree=pool_agree,
        ops_flag=ops_flag,
        r_flow=r_flow,
        r_spp=r_spp,
        ev_lost=ev_lost,
        pstate=pstate_arr,
        pump_stable=pump_stable_arr,
        pump_trans=pump_trans_arr,
        tripping=tripping_arr,
        drilling=drilling_arr,
        transfer=transfer_arr,
        dataq=dataq_arr,
        flow_usable=flow_usable_arr,
        n_clean=n_clean_arr,
    )


def main():
    ctx_map = json.load(open(os.path.join(HERE, "well_context.json"), encoding="utf-8"))
    f7 = json.load(open(os.path.join(HERE, "feats7.json"), encoding="utf-8"))
    neg_meta = json.load(open(os.path.join(HERE, "neg_fetch_meta.json"), encoding="utf-8"))

    usable_keys = sorted(k for k, c in f7["cases"].items() if c["rows"] and c["n_pool"] >= 2)
    t_start = time.time()

    pos_cases = []
    print(f"构建正样本 v8.4 特征 ({len(usable_keys)} 窗口)...", flush=True)
    for i, key in enumerate(usable_keys, 1):
        w, fld = key.split("/")
        dj = json.load(open(os.path.join(HERE, "wells", w, fld, "data.json"), encoding="utf-8"))
        lt = f7["cases"][key]["lt"]
        it = extract_1min_v84(dj, w, key, lt, ctx_map.get(w, {}), is_negative=False)
        if it is not None:
            pos_cases.append(it)
        if i % 35 == 0 or i == len(usable_keys):
            print(f"  pos {i}/{len(usable_keys)} ({time.time() - t_start:.1f}s)", flush=True)

    neg_cases = []
    print(f"构建负样本 v8.4 特征 ({len(neg_meta)} 口井)...", flush=True)
    for i, m in enumerate(neg_meta, 1):
        w = m["well"]
        dj = json.load(open(m["path"], encoding="utf-8"))
        end_ms = int(dj["grid"][0]) + (int(dj["grid"][2]) - 1) * int(dj["grid"][1])
        key = f"{w}/{m['date']}"
        it = extract_1min_v84(dj, w, key, end_ms, ctx_map.get(w, {}), is_negative=True)
        if it is not None:
            neg_cases.append(it)
    print(f"  neg {len(neg_cases)}/{len(neg_meta)} ({time.time() - t_start:.1f}s)", flush=True)

    live_dj = json.load(open(os.path.join(HERE, "case_bian31327", "data.json"), encoding="utf-8"))
    live_lt = int(datetime.strptime(live_dj["leak_t"], "%Y-%m-%d %H:%M").timestamp() * 1000)
    live_item = extract_1min_v84(live_dj, "边31-327", "边31-327/live", live_lt, ctx_map.get("边31-327", {}), is_negative=False)
    print(f"  live 边31-327 完成 ({time.time() - t_start:.1f}s total)", flush=True)

    pickle.dump(dict(pos=pos_cases, neg=neg_cases, live=live_item), open(OUT_CACHE, "wb"), protocol=pickle.HIGHEST_PROTOCOL)
    print(f"→ 已保存 {OUT_CACHE}")


if __name__ == "__main__":
    main()
