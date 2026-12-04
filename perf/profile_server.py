"""Profile a fixture-server run: wraps key hot functions with wall timers and
dumps cumulative per-function time (server-side, includes mock endpoints).

Usage:
  .venv/bin/python perf/run_e2e.py --runs 1 --profile --label prof
Reads perf/results/prof-profile.json after the run.
"""
