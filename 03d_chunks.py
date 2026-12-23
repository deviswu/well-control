# -*- coding: utf-8 -*-
"""块级任务表：生成 chunk_list.tsv（well, c0, outpath），已存在块不列

用法：python 03d_chunks.py [--year 2026]
"""
import sys, os, json, argparse
from datetime import datetime, timedelta
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
_argv = list(sys.argv)
import importlib.util
spec = importlib.util.spec_from_file_location("f3", os.path.join(HERE, "03_fetch.py"))
F3 = importlib.util.module_from_spec(spec)
sys.argv = [_argv[0]]
spec.loader.exec_module(F3)
sys.argv = _argv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", default="2026")
    a = ap.parse_args()
    jobs = F3.plan(F3.PRE_H, F3.POST_H)
    if a.year:
        jobs = [j for j in jobs if j[1][:4] in a.year.split(",")]
    lines, n = [], 0
    for w, t, d, chunks in jobs:
        pdir = os.path.join(d, "parts")
        os.makedirs(pdir, exist_ok=True)
        if os.path.exists(os.path.join(d, "data.json")):
            continue
        for c in chunks:
            p = os.path.join(pdir, "%d.json" % c)
            if os.path.exists(p):
                continue
            lines.append("%s\t%d\t%s" % (w, c, p))
            n += 1
    out = os.path.join(HERE, "chunk_list.tsv")
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("记录 %d 条；待取块 %d → %s" % (len(jobs), n, out))


if __name__ == "__main__":
    main()
