"""Scripted stand-in for a provider CLI, used only by tests.

Usage: fake_agent.py <scenario.json> <provider>
The scenario maps each provider to a list of attempt scripts; the Nth start of a provider plays
script N (the last one repeats). Each script: {"steps": [...], "exit": 0, "ignore_term": false}.
Steps: {"emit": {"type": ..., "data": {...}}}, {"write": [path, text]}, {"append": [path, text]},
{"delete": path}, {"copy": [src, dst]}, {"write_bytes": [path, [ints]]}, {"sleep": seconds}. Paths are relative to the working directory.
"""
import json
import os
import signal
import sys
import time


def main() -> int:
    scenario_path, provider = sys.argv[1], sys.argv[2]
    with open(scenario_path, encoding="utf-8") as f:
        scenario = json.load(f)
    counter = f"{scenario_path}.{provider}.count"
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    with open(counter + ".tmp", "w") as f:  # atomic, so a kill mid-write can't leave an empty counter
        f.write(str(n + 1))
    os.replace(counter + ".tmp", counter)
    scripts = scenario.get(provider) or [{"steps": [], "exit": 0}]
    script = scripts[min(n, len(scripts) - 1)]
    if script.get("ignore_term") and os.name != "nt":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    for step in script.get("steps", []):
        if "emit" in step:
            print(json.dumps(step["emit"]), flush=True)
        elif "write" in step:
            path, text = step["write"]
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        elif "append" in step:
            path, text = step["append"]
            with open(path, "a", encoding="utf-8") as f:
                f.write(text)
        elif "copy" in step:  # [src, dst]; a missing src fails the attempt (proves what the agent could see)
            src, dst = step["copy"]
            if not os.path.exists(src):
                print(json.dumps({"type": "message", "data": {"text": f"missing {src}"}}), flush=True)
                return 1
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            with open(src, "rb") as a, open(dst, "wb") as b:
                b.write(a.read())
        elif "write_bytes" in step:  # [path, list of ints]
            path, data = step["write_bytes"]
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "wb") as f:
                f.write(bytes(data))
        elif "write_env" in step:  # [path, VAR]: proves which environment the session got
            path, var = step["write_env"]
            with open(path, "w", encoding="utf-8") as f:
                f.write(os.environ.get(var, "<unset>"))
        elif "delete" in step:
            if os.path.exists(step["delete"]):
                os.remove(step["delete"])
        elif "sleep" in step:
            time.sleep(step["sleep"])
        elif "spawn_child" in step:  # leave a child process behind (like a dev server)
            import subprocess
            subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({float(step['spawn_child'])})"])
        elif "chatter" in step:  # emit a message every 0.1 s for N seconds
            end = time.time() + step["chatter"]
            while time.time() < end:
                print(json.dumps({"type": "message", "data": {"text": "still working"}}), flush=True)
                time.sleep(0.1)
    return int(script.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
