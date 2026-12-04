
import json, subprocess, sys, tempfile, time, shutil
from pathlib import Path
sys.path.insert(0, ".")
sys.path.insert(0, "perf")

label = sys.argv[1]
runs = 3
results = []

# build a store with existing completed tasks: copy a kept e2e run
import glob
src_run = sorted(glob.glob("/tmp/ilab-perf-final5-a01*/run-0"))[-1]

for run in range(runs):
    work = Path(tempfile.mkdtemp(prefix=f"ilab-startup-{label}-"))
    # copy the seeded store (outputs + inputs + source-data + settings)
    for item in ("outputs", "inputs", "source-data", "api-settings.json", "auth-settings.json", "webui-settings.json"):
        src = Path(src_run) / item
        if src.exists():
            if src.is_dir():
                shutil.copytree(src, work / item)
            else:
                shutil.copy2(src, work / item)
    port = 18700 + run
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(work),
        "CODEX_IMAGE_WEBUI_HOST": "127.0.0.1",
        "CODEX_IMAGE_WEBUI_PORT": str(port),
    }
    import os
    full_env = dict(os.environ)
    full_env.update(env)
    full_env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    full_env["ILAB_PERF_ROOT"] = str(work)
    full_env["ILAB_PERF_PORT"] = str(port)
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve().parent / "startup_target.py")],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=full_env, cwd=str(work),
    )
    interactive_at = None
    import urllib.request
    deadline = t0 + 30
    while time.perf_counter() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as resp:
                if resp.status == 200:
                    interactive_at = time.perf_counter()
                    break
        except Exception:
            time.sleep(0.05)
    startup_s = (interactive_at - t0) if interactive_at else -1

    # history/sidebar: first task list page load + one task detail
    t1 = time.perf_counter()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tasks/sidebar", timeout=5) as resp:
            listing = json.loads(resp.read())
        listing_s = time.perf_counter() - t1
        cards = listing.get("cards") or listing.get("tasks") or []
        detail_s = -1.0
        thumb_s = -1.0
        if cards:
            tid = cards[0].get("task_id") or cards[0].get("id")
            if tid:
                t2 = time.perf_counter()
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tasks/{tid}", timeout=5) as resp:
                    detail = json.loads(resp.read())
                detail_s = time.perf_counter() - t2
                outs = (detail.get("task") or {}).get("outputs") or []
                thumb_url = next((o.get("thumbnail_url") for o in outs if o.get("thumbnail_url")), None)
                if thumb_url:
                    t3 = time.perf_counter()
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{thumb_url}", timeout=5) as resp:
                        resp.read()
                    thumb_s = time.perf_counter() - t3
    except Exception as exc:
        listing_s = detail_s = -1.0
        print("api error:", exc, file=sys.stderr)
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    results.append({"startup_s": round(startup_s, 3), "history_listing_s": round(listing_s, 4), "task_detail_s": round(detail_s, 4), "thumbnail_fetch_s": round(thumb_s, 4)})
    shutil.rmtree(work, ignore_errors=True)

print(json.dumps({"label": label, "runs": results}))
