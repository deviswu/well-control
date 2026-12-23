#!/usr/bin/env bash
# 全流程复跑：组装 → judge_v4 回放 → 四检测器 → 报告
set -e
cd "$(dirname "$0")"
PY="C:/Users/admin/AppData/Local/Python/bin/python.exe"
export PYTHONIOENCODING=utf-8
echo "=== 1/4 组装 data.json"
"$PY" 03b_assemble.py | tail -3
echo "=== 2/4 judge_v4 回放"
"$PY" 04_replay.py | tail -8
echo "=== 3/4 四检测器对比"
"$PY" 05_detectors.py | tail -8
echo "=== 4/4 生成 HTML 报告"
"$PY" 07_report.py | tail -3
