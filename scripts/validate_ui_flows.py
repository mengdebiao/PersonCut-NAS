#!/usr/bin/env python3
"""Run browser acceptance against one isolated container, then remove its data."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "validation/private/ui-flow-work"
OUTPUT = ROOT / "validation/private/ui-flows"
NAME = "personcut-nas-ui-flows"
DOCKER = ["docker", "--context", "desktop-linux"]
PASSWORD = "ui-validation-only-20261227"
SCRIPTS = ["ui-routes", "ui-flows", "ui", "ui-polish", "ui-draft-save", "ui-assets", "ui-clip-navigation", "ui-number-controls", "ui-theme-menu", "ui-confirm-dialog", "ui-original-cleanup", "ui-cleanup-confirmation"]


def docker(*args):
    return subprocess.check_output([*DOCKER, *args], text=True, timeout=60)


def remove_container():
    ids = docker("ps", "-aq", "--filter", "name=^/" + NAME + "$", "--no-trunc").split()
    if not ids:
        return
    container = json.loads(docker("inspect", ids[0]))[0]
    assert container["Name"] == "/" + NAME
    assert container["Config"]["Labels"].get("personcut.validation") == "ui-flows"
    if container["State"]["Running"]:
        docker("stop", "--time", "10", ids[0])
    docker("rm", ids[0])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=["chrome", "webkit", "both"], default="both")
    parser.add_argument("--image", default="personcut-nas:0.0.1")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="Directory for this run's evidence")
    parser.add_argument("--scripts", nargs="+", choices=SCRIPTS, default=SCRIPTS,
                        help="Run selected suites; retain other results for this image")
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    image = json.loads(docker("image", "inspect", args.image))[0]["Id"]
    engines = ["chrome", "webkit"] if args.browser == "both" else [args.browser]
    result_path = output / "runner-result.json"
    results = json.loads(result_path.read_text()) if result_path.is_file() else []
    results = [result for result in results if result["image"] == image]
    for engine in engines:
        remove_container()
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/prepare_ui_flows.py"), "--reset"],
                       cwd=ROOT, check=True, env=os.environ | {"PYTHONPATH": str(ROOT)})
        target = output / engine
        target.mkdir(exist_ok=True)
        shutil.copyfile(WORK / "manifest.json", target / "fixture-manifest.json")
        try:
            docker("run", "-d", "--name", NAME, "--label", "com.docker.compose.project=personcut-nas",
                   "--label", "personcut.validation=ui-flows", "--cpus", "2", "--memory", "2g",
                   "--memory-swap", "2g", "--pids-limit", "128", "--user", f"{os.getuid()}:{os.getgid()}",
                   "--read-only", "--tmpfs", "/tmp:size=64m,mode=1777", "--log-opt", "max-size=1m",
                   "--log-opt", "max-file=2", "-p", "127.0.0.1:8092:8000", "-e", "PERSONCUT_PASSWORD=" + PASSWORD,
                   "-e", "ORT_THREADS=1", "-v", str(WORK / "data") + ":/data",
                   "-v", str(WORK / "exports") + ":/exports", "-v", str(WORK / "recordings") + ":/recordings:ro", image)
            for attempt in range(30):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:8092/health", timeout=2) as response:
                        assert json.load(response)["ready"]
                    break
                except (OSError, AssertionError):
                    if attempt == 29:
                        raise
                    time.sleep(1)
            env = os.environ | {"TEST_URL": "http://127.0.0.1:8092", "TEST_BROWSER": engine,
                                "TEST_PASSWORD": PASSWORD, "TEST_SOURCE": "/recordings/UI", "TEST_CONTAINER": NAME,
                                "TEST_BROWSERS": "chromium" if engine == "chrome" else "webkit"}
            for script in args.scripts:
                env["SCREENSHOT_DIR"] = str(target / script)
                with (target / (script + ".log")).open("w") as stream:
                    try:
                        completed = subprocess.run(["node", "tests/" + script + ".mjs"], cwd=ROOT,
                                                   env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
                        passed = completed.returncode == 0
                    except subprocess.TimeoutExpired:
                        stream.write("\nSuite exceeded the 600 second deadline\n")
                        passed = False
                result = dict(browser=engine, script=script, passed=passed, image=image)
                replaced = [r for r in results if r["browser"] == engine and r["script"] == script]
                if replaced:
                    with (output / "runner-history.jsonl").open("a") as history:
                        for previous in replaced:
                            history.write(json.dumps(previous) + "\n")
                results = [r for r in results if r["browser"] != engine or r["script"] != script]
                results.append(result)
                print(json.dumps(result), flush=True)
                result_path.write_text(json.dumps(results, indent=2) + "\n")
        finally:
            try:
                (target / "container.log").write_text(docker("logs", NAME))
            finally:
                remove_container()
                assert (WORK / ".personcut-ui-fixture").is_file()
                shutil.rmtree(WORK)
    if not all(result["passed"] for result in results):
        raise RuntimeError("Some browser suites failed; see validation/private/ui-flows")


if __name__ == "__main__":
    main()
