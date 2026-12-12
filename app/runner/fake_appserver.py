"""Scripted stand-in for `codex app-server --stdio`, used only by tests.

Usage: fake_appserver.py <scenario.json> <log.jsonl>
It answers initialize, thread/start, thread/resume and turn/start like codex-rs 0.166.0. After turn/start it sends
the scenario's "notifications" in order; a {"request": {...}} entry sends a server request and waits
for the client's reply. Every message received is appended to the log, so tests can check the order.
The Nth run plays scenario["runs"][N] (the last one repeats).
"""
import json
import os
import sys


def main() -> int:
    scenario_path, log_path = sys.argv[1], sys.argv[2]
    scenario = json.load(open(scenario_path, encoding="utf-8"))
    counter = scenario_path + ".count"
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(n + 1))
    runs = scenario["runs"]
    run = runs[min(n, len(runs) - 1)]

    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    log = open(log_path, "a", encoding="utf-8")
    for line in sys.stdin:
        msg = json.loads(line)
        log.write(json.dumps(msg) + "\n")
        log.flush()
        method = msg.get("method")
        if method == "initialize":
            send({"id": msg["id"], "result": {"userAgent": "fake"}})
        elif method == "thread/start":
            send({"id": msg["id"], "result": {"thread": {"id": "thr-1"}, "model": "gpt", "modelProvider": "openai",
                                             "cwd": msg["params"].get("cwd")}})
        elif method == "thread/resume":  # the web app's chat continues its thread (W-22)
            send({"id": msg["id"], "result": {"thread": {"id": msg["params"].get("threadId")}, "model": "gpt",
                                             "modelProvider": "openai", "cwd": msg["params"].get("cwd")}})
        elif method == "turn/start":
            send({"id": msg["id"], "result": {"turn": {"id": "turn-1", "status": "inProgress", "items": []}}})
            for note in run.get("notifications", []):
                if "stderr" in note:  # server log noise on stderr, like the real server's tracing output
                    sys.stderr.write(note["stderr"] + "\n")
                    sys.stderr.flush()
                    continue
                if "request" in note:
                    send(note["request"])
                    reply = json.loads(sys.stdin.readline())
                    log.write(json.dumps(reply) + "\n")
                    log.flush()
                else:
                    send(note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
