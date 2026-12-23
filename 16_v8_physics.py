# -*- coding: utf-8 -*-
"""16_v8_physics.py —— 严格因果 1 分钟物理残差 + 双尺度 CUSUM 井漏实时判读器 (v8)

完全自包含，直接读取 wells/<井>/<窗口>/data.json 与 case_bian31327/data.json（5 s 原始流）。
严格因果（时刻 m 仅使用 <= m 的历史数据，零未来信息泄漏）：
  1) 在线池体检 + 交集增量重构 + 因果跳变重标定（单池断续只剔除该池，不误杀整窗）
  2) 起下钻钢排代 vs 钻进新井眼容积补偿（按 DEPTH - BITDEP 与钻进态区分）
  3) FLOWIN 自动单位归一化 + 泵排量条件化返出率/立压在线基线（异常期冻结基线，防自污染）
  4) 1 分钟严格因果双尺度单边 CUSUM（快漏 + 慢漏）+ 2 分钟独立泵稳定失返快速通道
  5) 按井号严格分组的 5 折交叉验证（GroupKFold by well）+ 组分消融 + 边31-327 连续实况验证

输出：v8_cache.pkl（1 min 因果物理特征缓存）、v8_results.json（验证汇总）
"""
import os
import sys
import json
import time
import pickle
import statistics
import itertools
import importlib.util
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

spec_cb = importlib.util.spec_from_file_location("cb", os.path.join(HERE, "15_causal_baseline.py"))
cb = importlib.util.module_from_spec(spec_cb)
spec_cb.loader.exec_module(cb)

PIT_KEYS = ["PIT%d" % i for i in range(1, 15)]
CACHE_PATH = os.path.join(HERE, "v8_cache.pkl")
OUT_PATH = os.path.join(HERE, "v8_results.json")


def _extract_raw_arrays(dj):
    """把 data.json 转成 float64 数组 + 原始非缺失掩码（不前值填充，保持原始采样真实性）。"""
    t0, dt_ms, n = map(int, dj["grid"])
    data = dj["data"]
    arr = {}
    valid = {}
    needed = PIT_KEYS + [
        "FLOWIN", "FLOWOUTPC", "SPP", "DEPTH", "BITDEP",
        "PUMP1", "PUMP2", "PUMP3", "STROKESUM", "WOB", "ROP", "CASPR", "TGAS_OUT",
    ]
    for k in needed:
        col = data.get(k)
        if col is None:
            continue
        a = np.array([np.nan if v is None else float(v) for v in col[:n]], dtype=np.float64)
        if len(a) < n:
            pad = np.full(n - len(a), np.nan, dtype=np.float64)
            a = np.concatenate([a, pad])
        vm = np.isfinite(a)
        if vm.any():
            arr[k] = a
            valid[k] = vm
    return t0, dt_ms, n, arr, valid


def _causal_ffill_and_rebase(raw, vm, dt_s, jump_m3=0.5, jump_gap_s=60.0):
    """严格因果：前值保持 + 断续恢复跳变（>=60s 且 >=0.5 m³）实时扣除，绝不使用未来样本。"""
    n = len(raw)
    out = np.full(n, np.nan, dtype=np.float64)
    unvalid_s = np.zeros(n, dtype=np.float64)
    last_idx = -1
    last_raw = np.nan
    cum_jump = 0.0
    last_out = np.nan
    miss_run = 0
    for s in range(n):
        if vm[s]:
            v = raw[s]
            if last_idx >= 0 and (s - last_idx) * dt_s >= jump_gap_s and abs(v - last_raw) >= jump_m3:
                cum_jump += (v - last_raw)
            last_idx = s
            last_raw = v
            last_out = v - cum_jump
            out[s] = last_out
            miss_run = 0
        else:
            miss_run += 1
            unvalid_s[s] = miss_run * dt_s
            if last_idx >= 0:
                out[s] = last_out
    return out, unvalid_s


def _causal_ffill_simple(raw, vm):
    n = len(raw)
    out = np.full(n, np.nan, dtype=np.float64)
    last = np.nan
    for s in range(n):
        if vm[s]:
            last = raw[s]
        out[s] = last
    return out


def extract_1min_physics(dj, well_name, key_name, lt_ms):
    """从 5 s 原始流中按 1 分钟节拍严格因果提取物理特征。"""
    t0, dt_ms, n, raw_arr, vm_arr = _extract_raw_arrays(dj)
    dt_s = dt_ms / 1000.0
    spc = int(round(60000.0 / dt_ms))  # 12 samples per minute
    M = (n - 1) // spc  # minutes 1..M -> sample m*spc
    if M < 30:
        return None

    # 1. 因果预处理：泥浆池（含跳变重标定与缺口追踪）与工程通道
    pit_rebased = {}
    pit_raw_ff = {}
    pit_unval_s = {}
    pit_valid = {}
    for k in PIT_KEYS:
        if k in raw_arr:
            rb, uv = _causal_ffill_and_rebase(raw_arr[k], vm_arr[k], dt_s)
            pit_rebased[k] = rb
            pit_raw_ff[k] = _causal_ffill_simple(raw_arr[k], vm_arr[k])
            pit_unval_s[k] = uv
            pit_valid[k] = vm_arr[k]

    eng = {}
    for k in ("FLOWIN", "FLOWOUTPC", "SPP", "DEPTH", "BITDEP",
              "PUMP1", "PUMP2", "PUMP3", "STROKESUM", "WOB", "ROP", "CASPR", "TGAS_OUT"):
        if k in raw_arr:
            eng[k] = _causal_ffill_simple(raw_arr[k], vm_arr[k])

    # 2. 按分钟预聚合原始池体检原语（每分钟仅看该分钟内 12 个样本，再做 60 min 因果滑窗）
    present_pits = sorted(pit_rebased.keys())
    npits = len(present_pits)
    m_cov = np.zeros((npits, M), dtype=np.float64)
    m_min = np.full((npits, M), np.nan, dtype=np.float64)
    m_max = np.full((npits, M), np.nan, dtype=np.float64)
    m_nz = np.full((npits, M), 0.0, dtype=np.float64)
    m_gapbad = np.zeros((npits, M), dtype=bool)
    m_pend = np.full((npits, M), np.nan, dtype=np.float64)

    for pi, k in enumerate(present_pits):
        ra = raw_arr[k]
        vm = vm_arr[k]
        rb = pit_rebased[k]
        uv = pit_unval_s[k]
        for m in range(M):
            s0 = m * spc + 1
            s1 = (m + 1) * spc + 1  # inclusive of (m+1)*spc
            sl_vm = vm[s0:s1]
            m_cov[pi, m] = float(sl_vm.mean())
            if sl_vm.any():
                vals = ra[s0:s1][sl_vm]
                m_min[pi, m] = float(vals.min())
                m_max[pi, m] = float(vals.max())
                if len(vals) >= 2:
                    m_nz[pi, m] = float(np.median(np.abs(np.diff(vals)))) / dt_s
            # 该分钟末 6 个采样（30 s）中位数作为分钟末罐量（抗 5 s 毛刺）
            tail = rb[max(0, s1 - 6):s1]
            fin = tail[np.isfinite(tail)]
            if fin.size > 0:
                m_pend[pi, m] = float(np.median(fin))
            # 该分钟内是否出现或处于 >= 120s 缺口
            # 注意：缺口结束恢复那一点 unval_s[s-1]>=120 或当前连续缺失 >=120
            uv_win = uv[max(0, s0 - 1):s1]
            m_gapbad[pi, m] = bool((uv_win >= 120.0).any())

    # 3. 逐分钟严格因果递推
    ts_arr = np.array([t0 + (m + 1) * 60000 for m in range(M)], dtype=np.int64)
    dV_raw = np.zeros(M, dtype=np.float64)
    dV_net = np.zeros(M, dtype=np.float64)
    dV_naive = np.zeros(M, dtype=np.float64)
    sigma_1 = np.full(M, 0.03, dtype=np.float64)
    S_fast = np.zeros(M, dtype=np.float64)
    S_slow = np.zeros(M, dtype=np.float64)
    S_fast_naive = np.zeros(M, dtype=np.float64)
    S_slow_naive = np.zeros(M, dtype=np.float64)
    cum10 = np.zeros(M, dtype=np.float64)
    cum15 = np.zeros(M, dtype=np.float64)
    rate30 = np.zeros(M, dtype=np.float64)
    r_flow = np.full(M, np.nan, dtype=np.float64)
    r_spp = np.full(M, np.nan, dtype=np.float64)
    ev_lost = np.zeros(M, dtype=bool)
    ev_ext_5m = np.zeros(M, dtype=bool)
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
    pos_fi_hist = []  # for causal FLOWIN unit inference
    drive_hist = []   # pump drive history (L/s or SPM)
    pump_minutes = 0
    fp_ok_minutes = 0
    fp_vals_hist = []
    # 基线池：[(m, D, fp, spp)] —— 仅收录正常非异常点，防自污染
    base_buf = []
    dV_quiet_hist = []
    last_pstate = None
    trans_countdown = 0
    sf = ss = sf_n = ss_n = 0.0

    # 辅助：取分钟 m 的工程量中位数/端点
    def _seg(k, s_lo, s_hi):
        a = eng.get(k)
        if a is None:
            return np.empty(0)
        sl = a[max(0, s_lo):s_hi]
        return sl[np.isfinite(sl)]

    # 预提取分钟级关键工程值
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

    for m in range(M):
        s0 = m * spc + 1
        s1 = (m + 1) * spc + 1
        w0 = max(0, m - 59)
        g0 = max(0, m - 14)

        # (a) 因果干净池集合 C_m
        Cm = set()
        vtot_est = 0.0
        for pi, k in enumerate(present_pits):
            cov_w = float(m_cov[pi, w0:m + 1].mean())
            if cov_w < 0.50:
                continue
            mins_w = m_min[pi, w0:m + 1]
            maxs_w = m_max[pi, w0:m + 1]
            fin_min = mins_w[np.isfinite(mins_w)]
            fin_max = maxs_w[np.isfinite(maxs_w)]
            if fin_min.size == 0:
                continue
            mn = float(fin_min.min())
            mx = float(fin_max.max())
            if mx <= 0.5 or mn < -0.5 or (mx - mn) > 200.0:
                continue
            nz_med = float(np.median(m_nz[pi, w0:m + 1]))
            if nz_med > 0.5:
                continue
            if m_gapbad[pi, g0:m + 1].any():
                continue
            if np.isfinite(m_pend[pi, m]):
                Cm.add(pi)
                vtot_est += max(0.0, m_pend[pi, m])

        clean_sets.append(Cm)
        n_clean_arr[m] = len(Cm)

        # (b) 交集增量重构
        if m > 0:
            Im = clean_sets[m - 1] & Cm
            if len(Im) >= 2:
                dv = 0.0
                for pi in Im:
                    dv += (m_pend[pi, m] - m_pend[pi, m - 1])
                dV_raw[m] = dv
            else:
                dataq_arr[m] = True
                dV_raw[m] = 0.0
        else:
            dataq_arr[m] = True

        # (c) 倒罐/池间转移检测（过去 5 分钟公共池）
        if m >= 5:
            I5 = clean_sets[m - 5] & Cm
            if len(I5) >= 2:
                ups = downs = 0.0
                for pi in I5:
                    dd = m_pend[pi, m] - m_pend[pi, m - 5]
                    if dd > 0.05:
                        ups += dd
                    elif dd < -0.05:
                        downs += dd
                gross = min(ups, -downs)
                if ups > 0.25 and (-downs) > 0.25 and abs(ups + downs) < 0.5 * gross and abs(ups + downs) < 1.5:
                    transfer_arr[m] = True

        # (d) FLOWIN 单位因果归一化 (L/s) & 泵状态机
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
            # 早期冷启动兜底
            q_in = fi_raw * 1000.0 if fi_raw <= 0.15 else (fi_raw * 1000.0 / 60.0 if fi_raw <= 5.0 else fi_raw)

        spm = m_spm[m]
        pmax = m_pmax[m]
        stro_rate = 0.0
        if m >= 5 and np.isfinite(m_stro[m]) and np.isfinite(m_stro[m - 5]):
            stro_rate = (m_stro[m] - m_stro[m - 5]) / 5.0

        has_stro = np.isfinite(m_stro[m]) and m >= 5 and np.isfinite(m_stro[m - 5])
        if has_stro and stro_rate <= 0.2:
            ps = 0
        elif (np.isfinite(pmax) and pmax > 0.05) or (np.isfinite(spm) and spm > 5.0) or (np.isfinite(q_in) and q_in > 2.0) or (has_stro and stro_rate > 1.0):
            ps = 1
        else:
            ps = 0
        pstate_arr[m] = ps

        # 泵驱动量 D(m)：优先用规范化后的入口排量 Q_in，否则用总泵冲 SPM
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

        # (e) 因果返出率通道可用性
        fp = m_fp[m]
        if ps == 1 and np.isfinite(fp):
            pump_minutes += 1
            if fp > 0.02:
                fp_ok_minutes += 1
            fp_vals_hist.append(fp)
        if pump_minutes >= 10 and (fp_ok_minutes / pump_minutes) > 0.50 and float(np.median(fp_vals_hist[-200:])) > 0.05:
            flow_usable_arr[m] = True

        # (f) 实时钻进 / 起下钻 & 新井眼容积补偿 vs 起下钻排代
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

        if dataq_arr[m]:
            dV_net[m] = 0.0
            dV_naive[m] = 0.0
        else:
            # 朴素旧做法：无论钻进还是起下钻都减 dBIT * 0.0067
            dbit_clip = float(np.clip(dbit_1, -30.0, 30.0)) if abs(dbit_1) >= 0.02 else 0.0
            dV_naive[m] = dV_raw[m] - 0.0067 * dbit_clip
            # 新物理：钻进新井眼补偿约 0.030 m³/m；非钻进起下钻才扣钻具排代 0.0067 m³/m
            if is_drill and off_bot <= 5.0 and 0.0 < ddep_1 <= 2.0:
                dV_net[m] = dV_raw[m] + 0.030 * ddep_1
            elif abs(dbit_1) >= 0.05 and abs(dbit_1) <= 30.0:
                dV_net[m] = dV_raw[m] - 0.0067 * dbit_1
            else:
                dV_net[m] = dV_raw[m]

        # (g) 5 min 传统差分旁证（用于消融对照）
        if m >= 5:
            fp0, fp1 = m_fp[m - 5], m_fp[m]
            sp0, sp1 = m_spp[m - 5], m_spp[m]
            f_drop = (np.isfinite(fp0) and np.isfinite(fp1) and abs(fp0) >= 0.05 and (fp1 - fp0) / abs(fp0) <= -0.10)
            s_drop = (np.isfinite(sp0) and np.isfinite(sp1) and abs(sp0) >= 2e6 and (sp1 - sp0) / abs(sp0) <= -0.08)
            ev_ext_5m[m] = bool(f_drop or s_drop)

        # (h) 泵排量条件化水力基线残差（r_flow, r_spp, ev_lost）
        spp_v = m_spp[m]
        if pump_stable_arr[m] and not pump_trans_arr[m] and drv > 0:
            # 选取过去 [m-180, m-10] 内的静默基线（冷启动时退到 [0, m-5]）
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

            # 仅当当前点未表现出异常时才纳入基线缓冲（防止井漏把自己污染成新常态）
            anom_now = (sf > 0.5) or (np.isfinite(r_flow[m]) and r_flow[m] < -0.08) or (np.isfinite(r_spp[m]) and r_spp[m] < -0.06) or ev_lost[m]
            if not anom_now and (np.isfinite(fp) or np.isfinite(spp_v)):
                base_buf.append((m, drv, fp, spp_v))

        # (i) 因果静默噪声底 sigma_1 & 1 分钟双尺度 CUSUM
        if not dataq_arr[m] and not transfer_arr[m] and not tripping_arr[m] and not pump_trans_arr[m]:
            dV_quiet_hist.append(dV_net[m])
        floor_1 = max(0.015, min(0.05, 0.0025 * vtot_est / 15.0))
        if len(dV_quiet_hist) >= 15:
            qv = np.array(dV_quiet_hist[-120:], dtype=np.float64)
            mad = 1.4826 * float(np.median(np.abs(qv - np.median(qv))))
            aqv = np.sort(np.abs(qv))
            q25 = float(aqv[max(0, int(len(aqv) * 0.25) - 1)]) / 0.3186
            sig = max(floor_1, min(mad, q25))
        else:
            sig = max(floor_1, 0.03)
        sigma_1[m] = sig

        drift_fast = max(2.5 * sig, 0.05)
        drift_slow = max(1.2 * sig, 0.022)
        if dataq_arr[m] or transfer_arr[m] or tripping_arr[m] or pump_trans_arr[m]:
            sf *= 0.90
            ss *= 0.90
            sf_n *= 0.90
            ss_n *= 0.90
        else:
            sf = max(0.0, sf + (-dV_net[m] - drift_fast))
            ss = max(0.0, ss + (-dV_net[m] - drift_slow))
            sf_n = max(0.0, sf_n + (-dV_naive[m] - drift_fast))
            ss_n = max(0.0, ss_n + (-dV_naive[m] - drift_slow))
        S_fast[m], S_slow[m] = sf, ss
        S_fast_naive[m], S_slow_naive[m] = sf_n, ss_n

        cum10[m] = float(dV_net[max(0, m - 9):m + 1].sum())
        cum15[m] = float(dV_net[max(0, m - 14):m + 1].sum())
        if m >= 29:
            rate30[m] = float(-dV_net[m - 29:m + 1].sum() / 0.5)

    return dict(
        key=key_name,
        well=well_name,
        lt=lt_ms,
        t0=t0,
        t=ts_arr,
        dV_net=dV_net,
        dV_naive=dV_naive,
        sigma_1=sigma_1,
        S_fast=S_fast,
        S_slow=S_slow,
        S_fast_naive=S_fast_naive,
        S_slow_naive=S_slow_naive,
        cum10=cum10,
        cum15=cum15,
        rate30=rate30,
        r_flow=r_flow,
        r_spp=r_spp,
        ev_lost=ev_lost,
        ev_ext_5m=ev_ext_5m,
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


def build_or_load_cache(force=False):
    if os.path.exists(CACHE_PATH) and not force:
        return pickle.load(open(CACHE_PATH, "rb"))

    f7 = json.load(open(os.path.join(HERE, "feats7.json"), encoding="utf-8"))
    usable_keys = sorted(k for k, c in f7["cases"].items() if c["rows"] and c["n_pool"] >= 2)
    t_start = time.time()
    cases = []
    for i, key in enumerate(usable_keys, 1):
        w, fld = key.split("/")
        dp = os.path.join(HERE, "wells", w, fld, "data.json")
        dj = json.load(open(dp, encoding="utf-8"))
        lt = f7["cases"][key]["lt"]
        item = extract_1min_physics(dj, w, key, lt)
        if item is not None:
            cases.append(item)
        if i % 20 == 0 or i == len(usable_keys):
            print(f"  extracted {i}/{len(usable_keys)} ({time.time() - t_start:.1f}s)", flush=True)

    # 边31-327 连续实况（151 h）
    live_dj = json.load(open(os.path.join(HERE, "case_bian31327", "data.json"), encoding="utf-8"))
    from datetime import datetime
    live_lt = int(datetime.strptime(live_dj["leak_t"], "%Y-%m-%d %H:%M").timestamp() * 1000)
    live_item = extract_1min_physics(live_dj, "边31-327", "边31-327/live", live_lt)
    print(f"  extracted live case 边31-327 in {time.time() - t_start:.1f}s total", flush=True)

    cache = dict(cases=cases, live=live_item)
    pickle.dump(cache, open(CACHE_PATH, "wb"), protocol=pickle.HIGHEST_PROTOCOL)
    return cache


def compute_v82_cusum(c, use_naive=False):
    """基于 1 min 净增量序列计算严格因果 5 min 斜率噪声底 sig5 与双尺度 CUSUM（v8.2）。"""
    dV = c["dV_naive"] if use_naive else c["dV_net"]
    M = len(dV)
    cs = np.concatenate([[0.0], np.cumsum(dV)])
    cum5 = cs[1:] - cs[np.maximum(0, np.arange(M) - 4)]
    k5 = cum5 / np.minimum(5.0, np.arange(1, M + 1))
    sig5 = np.full(M, 0.035, dtype=np.float64)
    sf = np.zeros(M, dtype=np.float64)
    ss = np.zeros(M, dtype=np.float64)
    q_hist = []
    sf_v = ss_v = 0.0
    dq, trf, trip, ptr = c["dataq"], c["transfer"], c["tripping"], c["pump_trans"]
    for m in range(M):
        quiet = (not dq[m]) and (not trf[m]) and (not trip[m]) and (not ptr[m])
        if quiet and m >= 4:
            q_hist.append(float(k5[m]))
        if len(q_hist) >= 15:
            qv = np.array(q_hist[-120:], dtype=np.float64)
            mad = 1.4826 * float(np.median(np.abs(qv - np.median(qv))))
            aqv = np.sort(np.abs(qv))
            q25 = float(aqv[max(0, int(len(aqv) * 0.25) - 1)]) / 0.3186
            s = max(0.02, min(0.06, min(mad, q25)))
        else:
            s = 0.035
        sig5[m] = s
        if not quiet:
            sf_v *= 0.96
            ss_v *= 0.96
        else:
            loss_m = float(np.clip(-dV[m], -1.2, 1.2))
            df = max(0.04, min(0.10, 1.8 * s))
            ds = max(0.02, min(0.045, 0.9 * s))
            sf_v = max(0.0, min(15.0, sf_v + (loss_m - df)))
            ss_v = max(0.0, min(20.0, ss_v + (loss_m - ds)))
        sf[m], ss[m] = sf_v, ss_v
    return dict(cum5=cum5, k5=k5, sig5=sig5, sf=sf, ss=ss)


def compute_hyd_now(c, flow_th=-0.12, spp_th=-0.10):
    """严格因果 3 分钟中位水力残差命中标志（无空切片告警，防返出正常时立压单独误报）。"""
    rf = c["r_flow"]
    rp = c["r_spp"]
    ps = c["pstate"]
    pstab = c["pump_stable"]
    ptrans = c["pump_trans"]
    fu = c["flow_usable"]
    M = len(rf)
    hyd = np.zeros(M, dtype=bool)
    rf_l = rf.tolist()
    rp_l = rp.tolist()
    ps_l = ps.tolist()
    pstab_l = pstab.tolist()
    ptrans_l = ptrans.tolist()
    fu_l = fu.tolist()
    for m in range(M):
        if ps_l[m] != 1 or ptrans_l[m] or not pstab_l[m]:
            continue
        f_vals = [x for x in rf_l[max(0, m - 2):m + 1] if x == x]
        p_vals = [x for x in rp_l[max(0, m - 2):m + 1] if x == x]
        f_med = statistics.median(f_vals) if f_vals else None
        p_med = statistics.median(p_vals) if p_vals else None
        f_hit = (f_med is not None) and (f_med <= flow_th)
        flow_says_normal = bool(fu_l[m]) and (f_med is not None) and (f_med > -0.05)
        spp_eff = spp_th if fu_l[m] else min(spp_th, -0.15)
        p_hit = (p_med is not None) and (p_med <= spp_eff) and (not flow_says_normal)
        hyd[m] = (f_hit or p_hit)
    return hyd


def decide_v8(c, H_fast=2.5, H_slow=3.5, cum_min=2.0, flow_th=-0.14, spp_th=-0.10,
              confirm_pts=1, lost_pts=1, k_of_5=4, hyd_mem_max=10,
              use_naive_pit=False, use_5m_hyd=False, use_lost=True,
              step_min=5, _hyd_now=None):
    """基于 1 分钟因果原语，以 5 分钟决策节拍执行干净、无互打架的 v8.2 三级判决。"""
    M = len(c["t"])
    f82 = c["f82_naive"] if use_naive_pit else c["f82"]
    sf = f82["sf"]
    ss = f82["ss"]
    c5 = f82["cum5"]
    k5 = f82["k5"]
    s5 = f82["sig5"]

    ps = c["pstate"]
    pstab = c["pump_stable"]
    ptrans = c["pump_trans"]
    trip = c["tripping"]
    trf = c["transfer"]
    dq = c["dataq"]
    nc = c["n_clean"]
    lost = c["ev_lost"]
    c10 = c["cum10"]
    c15 = c["cum15"]
    r30 = c["rate30"]
    e5 = c["ev_ext_5m"]
    ts = c["t"]

    if use_5m_hyd:
        hyd_now = e5
    elif _hyd_now is not None:
        hyd_now = _hyd_now
    else:
        hyd_now = compute_hyd_now(c, flow_th=flow_th, spp_th=spp_th)

    sf_l = sf.tolist()
    ss_l = ss.tolist()
    c5_l = c5.tolist()
    k5_l = k5.tolist()
    s5_l = s5.tolist()
    ps_l = ps.tolist()
    pstab_l = pstab.tolist()
    ptrans_l = ptrans.tolist()
    trip_l = trip.tolist()
    trf_l = trf.tolist()
    dq_l = dq.tolist()
    nc_l = nc.tolist()
    lost_l = lost.tolist()
    c10_l = c10.tolist()
    c15_l = c15.tolist()
    r30_l = r30.tolist()
    hyd_l = hyd_now.tolist()
    t_l = ts.tolist()

    out = []
    lost_run = 0
    cand_run = 0
    cand_buf = []
    hyd_mem_left = 0

    for m in range(0, M, step_min):
        if ps_l[m] == 1:
            if hyd_l[m]:
                hyd_mem_left = hyd_mem_max
            elif hyd_mem_left > 0:
                hyd_mem_left -= step_min
        else:
            hyd_mem_left = 0

        if dq_l[m] or nc_l[m] < 2:
            lost_run = 0
            cand_run = 0
            cand_buf.append(0)
            out.append(dict(t=t_l[m], lv=0, dir="", cum=c15_l[m]))
            continue

        # 路径 A：泵稳定失返独立通道 + 池体积实跌
        path_a = False
        if use_lost and lost_l[m] and pstab_l[m] and not ptrans_l[m] and not trf_l[m] and not trip_l[m]:
            lost_run += 1
            need_lost = lost_pts if step_min >= 5 else 2
            if lost_run >= need_lost and c10_l[m] <= -0.8 and c15_l[m] <= -0.8 and c5_l[m] < -0.15:
                path_a = True
        else:
            lost_run = 0

        # 路径 B：物理 CUSUM + 持续净跌 + 泵条件化水力残差
        ks_now = -k5_l[m] / max(0.02, s5_l[m])
        pit_cusum = (sf_l[m] >= H_fast) or (ss_l[m] >= H_slow)
        pit_strong = (pit_cusum and (c15_l[m] <= -cum_min) and (c5_l[m] <= -0.20)
                      and (ks_now >= 3.0 or r30_l[m] >= 3.0))
        hyd_ok = hyd_l[m] or (hyd_mem_left > 0)

        cand = int(ps_l[m] == 1 and not trf_l[m] and not trip_l[m] and not ptrans_l[m]
                   and pit_strong and hyd_ok)
        cand_buf.append(cand)
        cand_run = (cand_run + 1) if cand == 1 else 0

        if step_min >= 5:
            path_b = (cand == 1) and (cand_run >= confirm_pts)
        else:
            path_b = (cand == 1) and (sum(cand_buf[-5:]) >= k_of_5)

        if path_a or path_b:
            lv, dr = 3, "漏"
        elif pit_cusum and c15_l[m] <= -1.0:
            lv, dr = 2, "漏"
        elif c15_l[m] <= -0.5:
            lv, dr = 1, "漏"
        else:
            lv, dr = 0, ""

        out.append(dict(t=t_l[m], lv=lv, dir=dr, cum=c15_l[m]))
    return out


def eval_v8_cases(cases, hyd_cache=None, **cfg):
    if hyd_cache is not None:
        return cb.eval_strict(cases, lambda c: decide_v8(c, _hyd_now=hyd_cache[c["key"]], **cfg))
    return cb.eval_strict(cases, lambda c: decide_v8(c, **cfg))


def group_kfold_indices(cases, k=5):
    """按井号严格分组（同一口井绝不跨折），均衡分配窗口数到 k 折。"""
    by_well = {}
    for idx, c in enumerate(cases):
        by_well.setdefault(c["well"], []).append(idx)
    wells_sorted = sorted(by_well.keys(), key=lambda w: (-len(by_well[w]), w))
    folds = [[] for _ in range(k)]
    for w in wells_sorted:
        f_idx = min(range(k), key=lambda j: len(folds[j]))
        folds[f_idx].extend(by_well[w])
    return folds


def precompute_grid(cases):
    grid = dict(
        H_fast=[2.0, 2.5, 3.0],
        H_slow=[2.8, 3.5, 4.2],
        cum_min=[1.8, 2.2],
        flow_th=[-0.11, -0.14, -0.17],
        spp_th=[-0.10, -0.14],
        confirm_pts=[1, 2],
        lost_pts=[1, 2],
    )
    keys = list(grid.keys())
    combos = [dict(zip(keys, v)) for v in itertools.product(*[grid[k] for k in keys])]
    print(f"\nPrecomputing {len(combos)} grid configs (5-min tick) across {len(cases)} cases...", flush=True)
    hyd_by_pair = {}
    for ft, st_ in itertools.product(grid["flow_th"], grid["spp_th"]):
        hyd_by_pair[(ft, st_)] = {c["key"]: compute_hyd_now(c, flow_th=ft, spp_th=st_) for c in cases}

    t0 = time.time()
    all_case_res = []
    for ci, cfg in enumerate(combos, 1):
        hc = hyd_by_pair[(cfg["flow_th"], cfg["spp_th"])]
        r = eval_v8_cases(cases, hyd_cache=hc, **cfg)
        all_case_res.append((cfg, r["per_case"]))
        if ci % 108 == 0 or ci == len(combos):
            print(f"  grid {ci}/{len(combos)} ({time.time() - t0:.1f}s)", flush=True)
    return all_case_res


def select_group_cv(cases, all_case_res, max_fa_bg_day, max_fa_ev_day, name):
    """在 5 折按井分组交叉验证内搜参，输出严格样本外（Out-Of-Fold）拼接结果与折中位代表配置。"""
    folds = group_kfold_indices(cases, k=5)
    oof_tls = [None] * len(cases)
    chosen_cfgs = []

    for fi, val_idxs in enumerate(folds):
        val_set = set(val_idxs)
        train_idxs = [i for i in range(len(cases)) if i not in val_set]

        best = None
        for cfg, pcases in all_case_res:
            tr_bg_ev = sum(pcases[i]["bg_ev"] for i in train_idxs)
            tr_bg_h = sum(pcases[i]["bg_h"] for i in train_idxs)
            fa_bg_d = tr_bg_ev / max(1e-9, tr_bg_h) * 24.0
            tr_pre_ev = sum(pcases[i]["pre3_ev"] for i in train_idxs)
            tr_pre_h = sum(pcases[i]["pre_h"] for i in train_idxs)
            fa_ev_d = tr_pre_ev / max(1e-9, tr_pre_h) * 24.0
            h30 = sum(1 for i in train_idxs if pcases[i]["hit3_30m"]) / len(train_idxs)
            h4h = sum(1 for i in train_idxs if pcases[i]["hit3_4h"]) / len(train_idxs)
            if fa_bg_d <= max_fa_bg_day and fa_ev_d <= max_fa_ev_day:
                score = (0.5 * h30 + h4h, -fa_bg_d, -fa_ev_d)
                if best is None or score > best[0]:
                    best = (score, cfg)
        if best is None:
            best_fb = min(
                all_case_res,
                key=lambda x: (
                    sum(x[1][i]["bg_ev"] for i in train_idxs) / max(1e-9, sum(x[1][i]["bg_h"] for i in train_idxs)),
                    -sum(1 for i in train_idxs if x[1][i]["hit3_4h"]),
                ),
            )
            best = ((0.0,), best_fb[0])

        cfg_sel = best[1]
        chosen_cfgs.append(cfg_sel)
        for i in val_idxs:
            oof_tls[i] = decide_v8(cases[i], **cfg_sel)

    oof_metrics = cb.eval_strict(cases, lambda c: oof_tls[cases_idx[c["key"]]])
    print(
        f"  CV [{name}] done -> OOF 4h={oof_metrics['hit3_4h_pct']}%, 30m={oof_metrics['hit3_30m_pct']}%, "
        f"early={oof_metrics['hit3_early_pct']}%, FA_bg/d={oof_metrics['fa_bg_ev_per_day']}, "
        f"FA_ev/d={oof_metrics['fa_ev_per_day']}, Ch4.5h={oof_metrics['chance_45h_l3_pct']}%"
    )
    return oof_metrics, oof_tls, chosen_cfgs


def eval_live_case(live_item, cfg):
    """在边31-327 连续 151 h（漏前 24 h / 漏后 128 h）上评估（兼报远前60m误报与首报提前量）。"""
    L = decide_v8(live_item, **cfg)
    lt = live_item["lt"]
    lo_30 = lt - 30 * 60000
    lo_60 = lt - 60 * 60000
    lo_90 = lt - 90 * 60000
    l3_pre30 = [o for o in L if o["t"] < lo_30 and o["lv"] >= 3 and o["dir"] == "漏"]
    l3_pre60 = [o for o in L if o["t"] < lo_60 and o["lv"] >= 3 and o["dir"] == "漏"]
    l3_all = [o for o in L if o["lv"] >= 3 and o["dir"] == "漏"]
    l3_inw = [o for o in L if lo_90 <= o["t"] <= lt + 4 * 3600000 and o["lv"] >= 3 and o["dir"] == "漏"]
    first_l3 = min([o["t"] for o in l3_inw], default=None)
    lead_min = round((lt - first_l3) / 60000.0, 1) if first_l3 else None
    pre_h = (lo_30 - live_item["t"][0]) / 3600000.0
    return dict(
        span_h=round((live_item["t"][-1] - live_item["t"][0]) / 3600000.0, 1),
        pre_h=round(pre_h, 1),
        pre30_l3_evs=len(cb.merge_l3_events(l3_pre30)),
        pre60_l3_evs=len(cb.merge_l3_events(l3_pre60)),
        first_l3_lead_min=lead_min,
        total_l3_pts=len(l3_all),
    )


def main():
    global cases_idx
    cache = build_or_load_cache(force=False)
    cases = cache["cases"]
    live = cache["live"]
    cases_idx = {c["key"]: i for i, c in enumerate(cases)}

    # 基于缓存 1 min 净增量即时补充 v8.2 5-min 斜率噪声与物理 CUSUM
    for c in cases:
        c["f82"] = compute_v82_cusum(c, use_naive=False)
        c["f82_naive"] = compute_v82_cusum(c, use_naive=True)
    live["f82"] = compute_v82_cusum(live, use_naive=False)
    live["f82_naive"] = compute_v82_cusum(live, use_naive=True)

    sel_keys = set(json.load(open(os.path.join(HERE, "sel100.json"), encoding="utf-8"))["keys"])
    c100 = [c for c in cases if c["key"] in sel_keys]
    hold39 = [c for c in cases if c["key"] not in sel_keys and len(c["t"]) >= 500]
    w100 = set(c["well"] for c in c100)
    hold_strict = [c for c in hold39 if c["well"] not in w100]

    # 载入同口径基准对照
    base_rep = json.load(open(os.path.join(HERE, "causal_baseline.json"), encoding="utf-8"))
    v7_cf = base_rep["usable140"]["v7_causal_fixed"]

    # 1. 严格按井分组 5 折交叉验证（预计算一次网格，供两个工作点共享）
    all_case_res = precompute_grid(cases)
    oof_lowfa, oof_lowfa_tls, cfgs_lowfa = select_group_cv(
        cases, all_case_res, max_fa_bg_day=0.50, max_fa_ev_day=0.75, name="v8.2_lowFA"
    )
    oof_matched, oof_matched_tls, cfgs_matched = select_group_cv(
        cases, all_case_res,
        max_fa_bg_day=v7_cf["fa_bg_ev_per_day"],
        max_fa_ev_day=v7_cf["fa_ev_per_day"],
        name="v8.2_matchedFA",
    )

    # 分集 OOF 指标（sel100 / hold39 / hold_strict_wells）
    def oof_subset(sub_cases, oof_tls):
        m = cb.eval_strict(sub_cases, lambda c: oof_tls[cases_idx[c["key"]]])
        return {k: v for k, v in m.items() if k != "per_case"}

    subsets_oof = {}
    for sname, sc in [("usable140", cases), ("sel100", c100), ("hold39", hold39), ("hold_strict_wells", hold_strict)]:
        subsets_oof[sname] = dict(
            v8_2_matchedFA=oof_subset(sc, oof_matched_tls),
            v8_2_lowFA=oof_subset(sc, oof_lowfa_tls),
        )

    # 取折间代表参数做固定配置消融与实况验证
    def median_cfg(cfgs):
        out = {}
        for k in cfgs[0]:
            vals = [x[k] for x in cfgs]
            out[k] = statistics.median_low(vals)
        return out

    rep_cfg_lowfa = median_cfg(cfgs_lowfa)
    rep_cfg_matched = median_cfg(cfgs_matched)

    # 2. 消融实验（基于 rep_cfg_matched，在全部 140 窗严格因果对比）
    ablations = [
        ("v8.2_physics (full)", dict(rep_cfg_matched)),
        ("  - no pump-cond hyd (5m diff)", dict(rep_cfg_matched, use_5m_hyd=True)),
        ("  - no new-hole comp (naive disp)", dict(rep_cfg_matched, use_naive_pit=True)),
        ("  - no lost-return fast chan", dict(rep_cfg_matched, use_lost=False)),
        ("  - 1-min tick (k_of_5=4)", dict(rep_cfg_matched, step_min=1, k_of_5=4)),
    ]
    abl_res = []
    for aname, acfg in ablations:
        m = eval_v8_cases(cases, **acfg)
        abl_res.append((aname, {k: v for k, v in m.items() if k != "per_case"}))

    # 3. 边31-327 连续实况对照
    live_matched = eval_live_case(live, rep_cfg_matched)
    live_lowfa = eval_live_case(live, rep_cfg_lowfa)

    # 打印汇总表
    print("\n" + "=" * 105)
    print("STRICTLY CAUSAL COMPARISON ON ALL 140 USABLE WINDOWS (86 WELLS)")
    print("=" * 105)
    hdr = f"{'Model':32s} {'4h3%':>6s} {'60m3%':>6s} {'30m3%':>6s} {'erly3%':>6s} {'leadMed':>7s} {'FA_ev/d':>8s} {'FA_bg/d':>8s} {'Ch4.5h%':>8s}"
    print(hdr)
    for mname in ("v4", "v6", "v7_orig", "v7_causal", "v7_causal_fixed"):
        r = base_rep["usable140"][mname]
        print(f"{mname:32s} {r['hit3_4h_pct']:5.1f}% {r['hit3_60m_pct']:5.1f}% {r['hit3_30m_pct']:5.1f}% "
              f"{r['hit3_early_pct']:5.1f}% {str(r['lead_true_med']):>7s} {r['fa_ev_per_day']:8.2f} "
              f"{r['fa_bg_ev_per_day']:8.2f} {r['chance_45h_l3_pct']:7.1f}%")
    for mname, r in [("v8.2_OOF_matchedFA (GroupKFold)", oof_matched), ("v8.2_OOF_lowFA (GroupKFold)", oof_lowfa)]:
        print(f"{mname:32s} {r['hit3_4h_pct']:5.1f}% {r['hit3_60m_pct']:5.1f}% {r['hit3_30m_pct']:5.1f}% "
              f"{r['hit3_early_pct']:5.1f}% {str(r['lead_true_med']):>7s} {r['fa_ev_per_day']:8.2f} "
              f"{r['fa_bg_ev_per_day']:8.2f} {r['chance_45h_l3_pct']:7.1f}%")

    print("\n--- Subsets (OOF Unseen-Well Validation) ---")
    for sname in ("sel100", "hold39", "hold_strict_wells"):
        print(f"  [{sname}]")
        for mname in ("v4", "v6", "v7_causal_fixed"):
            r = base_rep[sname][mname]
            print(f"    {mname:24s} 4h={r['hit3_4h_pct']:5.1f}% 30m={r['hit3_30m_pct']:5.1f}% FA_bg/d={r['fa_bg_ev_per_day']:4.2f} Ch4.5h={r['chance_45h_l3_pct']:4.1f}%")
        for mname in ("v8_2_matchedFA", "v8_2_lowFA"):
            r = subsets_oof[sname][mname]
            print(f"    {mname:24s} 4h={r['hit3_4h_pct']:5.1f}% 30m={r['hit3_30m_pct']:5.1f}% FA_bg/d={r['fa_bg_ev_per_day']:4.2f} Ch4.5h={r['chance_45h_l3_pct']:4.1f}%")

    print("\n--- Component Ablation (140 usable windows, strictly causal) ---")
    for aname, r in abl_res:
        print(f"{aname:32s} {r['hit3_4h_pct']:5.1f}% {r['hit3_60m_pct']:5.1f}% {r['hit3_30m_pct']:5.1f}% "
              f"{r['hit3_early_pct']:5.1f}% {str(r['lead_true_med']):>7s} {r['fa_ev_per_day']:8.2f} "
              f"{r['fa_bg_ev_per_day']:8.2f} {r['chance_45h_l3_pct']:7.1f}%")

    print("\n--- Representative Configs ---")
    print("v8.2_matchedFA:", rep_cfg_matched)
    print("v8.2_lowFA    :", rep_cfg_lowfa)

    print("\n--- Live Case 边31-327 (151h total, 24h pre-leak) ---")
    print("v8.2_matchedFA:", live_matched)
    print("v8.2_lowFA    :", live_lowfa)

    out = dict(
        baseline=base_rep,
        v8_2_oof=subsets_oof,
        rep_cfg_matched=rep_cfg_matched,
        rep_cfg_lowfa=rep_cfg_lowfa,
        cfgs_matched=cfgs_matched,
        cfgs_lowfa=cfgs_lowfa,
        ablation=[dict(name=a, metrics=b) for a, b in abl_res],
        live=dict(matchedFA=live_matched, lowFA=live_lowfa),
    )
    json.dump(out, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
