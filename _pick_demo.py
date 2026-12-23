# -*- coding: utf-8 -*-
"""挑一个「演示友好」的窗口：v7 在事件期给出三级、且三级点之前有完整的二级爬坡。"""
import os, sys, json, importlib.util, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ev = load("ev", "08_eval7.py")
r10 = load("r10", "10_final7.py")
V7 = r10.V7_FINAL
print("V7 config:", json.dumps({k: (list(v) if isinstance(v, tuple) else v) for k, v in V7.items()}, ensure_ascii=False))

cs = [c for c in ev.load_cases() if c["pts"]]
ev.add_derived(cs)
print("cases:", len(cs))

rows = []
for c in cs:
    L = ev.levels_v7(c["pts"], flow_usable=c["flow_usable"], **V7)
    m = ev.eval_case(c, L)
    l3 = [i for i, o in enumerate(L) if o["lv"] >= 3 and o["dir"] == "漏"]
    l2 = [i for i, o in enumerate(L) if o["lv"] == 2 and o["dir"] == "漏"]
    l1 = [i for i, o in enumerate(L) if o["lv"] == 1]
    rows.append(dict(key=c["key"], lt=c["lt"], npool=c["n_pool"], vtot=c["vtotal"],
                     flow=c["flow_usable"], n=len(L), h3=m["hit3"], l3=len(l3), l2=len(l2), l1=len(l1),
                     lead=m["lead"], first3=m["first3"], first=m["first"],
                     l3first=(L[l3[0]]["t"] if l3 else None)))

good = [r for r in rows if r["h3"] and r["l2"] >= 3 and r["l3"] >= 2 and r["npool"] >= 3]
good.sort(key=lambda r: (-r["l2"], -r["l3"]))
for r in good[:15]:
    print(json.dumps(r, ensure_ascii=False))
json.dump(rows, open(os.path.join(HERE, "_demo_rows.json"), "w", encoding="utf-8"), ensure_ascii=False)
print("total h3:", sum(1 for r in rows if r["h3"]), "/", len(rows))
