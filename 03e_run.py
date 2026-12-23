# -*- coding: utf-8 -*-
"""看门狗调度：进程级并行取块，单块硬超时（默认 150 s），超时/失败自动进入下一轮重试

用法：python 03e_run.py [--workers 8] [--timeout 150] [--rounds 4] [--file chunk_list.tsv]
"""
import sys, os, json, time, subprocess, argparse
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def log(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--file", default=os.path.join(HERE, "chunk_list.tsv"))
    a = ap.parse_args()
    todo = []
    for ln in open(a.file, encoding="utf-8"):
        p = ln.rstrip("\n").split("\t")
        if len(p) == 3 and not os.path.exists(p[2]):
            todo.append(p)
    log("待取块 %d，并发 %d，单块超时 %ds" % (len(todo), a.workers, a.timeout))
    t_start = time.time()
    for rnd in range(1, a.rounds + 1):
        if not todo:
            break
        log("=== 第 %d 轮：%d 块" % (rnd, len(todo)))
        pend = list(todo)
        todo = []
        running = {}
        done = 0
        while pend or running:
            while pend and len(running) < a.workers:
                w, c, p = pend.pop(0)
                pr = subprocess.Popen([PY, os.path.join(HERE, "fetch_chunk.py"), w, c, p],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      env=ENV, cwd=HERE)
                running[pr] = (w, c, p, time.time())
            time.sleep(1.0)
            for pr in list(running):
                w, c, p, t0 = running[pr]
                if pr.poll() is None:
                    if time.time() - t0 > a.timeout:
                        pr.kill()
                        log("  ⌛超时 %s %s" % (w, os.path.basename(os.path.dirname(p))))
                        running.pop(pr)
                        todo.append([w, c, p])
                    continue
                out = (pr.stdout.read() or b"").decode("utf-8", "replace").strip()
                running.pop(pr)
                done += 1
                if os.path.exists(p):
                    pass
                else:
                    todo.append([w, c, p])
                if done % 20 == 0:
                    el = time.time() - t_start
                    log("  完成 %d  剩余本轮 %d  重试队列 %d  %.1f 块/min" % (
                        done, len(running) + len(pend), len(todo), done / (el / 60)))
        el = time.time() - t_start
        left = sum(1 for x in todo if not os.path.exists(x[2]))
        log("第 %d 轮结束：已用 %.0f min，仍有 %d 块未取" % (rnd, el / 60, left))
        todo = [x for x in todo if not os.path.exists(x[2])]
    log("取数结束，总计 %.0f min" % ((time.time() - t_start) / 60))


if __name__ == "__main__":
    main()
