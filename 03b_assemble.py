# -*- coding: utf-8 -*-
"""增量组装：把已取满 6 块的记录组装成 data.json（下载未完成时也能先跑分析）

用法：python 03b_assemble.py
"""
import sys, os, json
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import importlib.util
spec = importlib.util.spec_from_file_location("f3", os.path.join(HERE, "03_fetch.py"))
F3 = importlib.util.module_from_spec(spec)
sys.argv = [sys.argv[0]]
spec.loader.exec_module(F3)

NEED = max(3, (F3.PRE_H + F3.POST_H) // F3.CHUNK_H - 3)   # 允许缺块（≥3 块即组装）


def main():
    metas = []
    for w in sorted(os.listdir(F3.WELLS_DIR)):
        wd = os.path.join(F3.WELLS_DIR, w)
        if not os.path.isdir(wd):
            continue
        for r in sorted(os.listdir(wd)):
            d = os.path.join(wd, r)
            pdir = os.path.join(d, "parts")
            if not os.path.isdir(pdir):
                continue
            parts = [f for f in os.listdir(pdir) if f.endswith(".json")]
            if len(parts) < NEED:
                continue
            meta_f = os.path.join(d, "meta.json")
            if os.path.exists(os.path.join(d, "data.json")) and os.path.exists(meta_f):
                metas.append(json.load(open(meta_f, encoding="utf-8")))
                continue
            t = "%s-%s-%s %s:%s" % (r[0:4], r[4:6], r[6:8], r[9:11], r[11:13])
            chunks = sorted(int(f[:-5]) for f in parts)
            job = (w, t, d, chunks)
            m = F3.assemble(job, d)
            json.dump(m, open(meta_f, "w", encoding="utf-8"), ensure_ascii=False)
            metas.append(m)
            print("组装 %-16s %s %d块 %d通道 %5.1f MB" % (m["well"], m["leak_t"], m["n_chunks"],
                                                        m["n_chan"], m["size_mb"]), flush=True)
    json.dump(metas, open(os.path.join(HERE, "fetch_meta.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("已组装 %d 条" % len(metas))


if __name__ == "__main__":
    main()
