# -*- coding: utf-8 -*-
"""09_search7.py —— v7 融合规则参数搜索（约束：期外报警级 ≤ 0.10 条/h，即论文验收口径）

在 feats7.json 上遍历参数组合，输出：
  search7.json —— 全部组合的指标、Pareto 前沿、推荐配置
"""
import os, json, itertools, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "search7.json")

spec = importlib.util.spec_from_file_location("ev", os.path.join(HERE, "08_eval7.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

GRID = dict(
    confirm_min=[None, 5, 10, 15],
    ev_cover=[0.4, 0.5, 0.6],
    event_gap_min=[20, 30],
    min_seg_pts=[2, 3, 4],
    gate_cum=[1.5, 2.0, 3.0],
    transfer_cum_max=[1.0, 2.0],
)


def main():
    cases = ev.load_cases()
    ev.add_derived(cases)
    print("窗口 %d，判读点 %d" % (len(cases), sum(len(c["pts"]) for c in cases)))

    keys = list(GRID)
    rows, best = [], None
    total = 1
    for k in keys:
        total *= len(GRID[k])
    print("组合数 %d" % total)
    for n, combo in enumerate(itertools.product(*[GRID[k] for k in keys]), 1):
        cfg = dict(ev.V7_BASE)
        cfg.update(dict(zip(keys, combo)))
        r = ev.run_v7(cases, "grid", **cfg)
        M = r["metrics"]
        row = dict(cfg=dict(zip(keys, combo)),
                   hit3=M["hit3_rate"], hit2=M["hit2_rate"], hit2a=M["hit2a_rate"],
                   pre3=M["pre3_per_h"], pre2=M["pre2_per_h"], opp3=M["opp3_pct"],
                   lead_med=M["lead_med"], lead_min=M["lead_min"])
        rows.append(row)
        # 约束：期外报警级 ≤ 0.10 条/h；目标：先二级任向命中率，再三级漏向命中率
        if M["pre3_per_h"] <= 0.10:
            key = (M["hit2a_rate"], M["hit3_rate"], -M["pre3_per_h"])
            if best is None or key > best[0]:
                best = (key, row)
        if n % 40 == 0:
            print("  %d/%d ..." % (n, total), flush=True)

    rows.sort(key=lambda r: (-r["hit2a"], r["pre3"]))
    # Pareto：hit2a 越大越好、pre3 越小越好
    pareto, best_pre = [], 1e9
    for r in sorted(rows, key=lambda x: (-x["hit2a"], x["pre3"])):
        if r["pre3"] < best_pre - 1e-9:
            pareto.append(r)
            best_pre = r["pre3"]

    print("\n=== 约束内最优（期外≤0.10 条/h）===")
    print(json.dumps(best[1], ensure_ascii=False, indent=1))
    print("\n=== Pareto 前沿（%d 点）===" % len(pareto))
    for r in pareto[:14]:
        print("hit2任向 %5.1f%% | hit3漏 %5.1f%% | 期外 %6.3f/h | 机会 %5.2f%% | %s" %
              (r["hit2a"], r["hit3"], r["pre3"], r["opp3"],
               {k: v for k, v in r["cfg"].items() if k in ("confirm_min", "ev_cover", "min_seg_pts")}))

    json.dump(dict(all=rows, pareto=pareto, best=best[1], grid=GRID),
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("\n→ search7.json（%d 组合）" % len(rows))


if __name__ == "__main__":
    main()
