"""Claude Code PermissionRequest hook for the web app's chat (stage 2, TODO W-21).

Claude Code runs this when a tool call needs approval. It forwards the request to the app, which shows Allow
and Deny buttons in the chat, waits for your click, and prints Claude Code's decision. If the app can't be
reached or nobody answers in time, the call is denied, never allowed.
Env: AI_RULES_APP_URL, AI_RULES_APP_TOKEN, AI_RULES_CHAT (set by the app for the chat's Claude process).
"""
import json
import os
import sys
import urllib.request


def decide(behavior: str, message: str = "") -> None:
    decision = {"behavior": behavior}
    if behavior == "deny":
        decision["message"] = message or "Denied in Helm."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))


def main() -> None:
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        request = {}
    url, token, chat = (os.environ.get(k, "") for k in ("AI_RULES_APP_URL", "AI_RULES_APP_TOKEN", "AI_RULES_CHAT"))
    if not url or not token:
        return decide("deny", "Helm isn't running to approve this.")
    body = json.dumps({"chat": chat, "tool_name": request.get("tool_name"), "tool_input": request.get("tool_input"),
                       "session_id": request.get("session_id")}).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/api/hook/permission", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-AI-Rules-Token": token,
                                          "Host": "127.0.0.1"})
    try:
        with urllib.request.urlopen(req, timeout=590) as r:
            answer = json.loads(r.read() or b"{}")
    except Exception as e:  # app gone, timeout: never allow by default
        return decide("deny", f"Helm didn't answer ({type(e).__name__}).")
    decide("allow" if answer.get("behavior") == "allow" else "deny", answer.get("message", ""))


if __name__ == "__main__":
    main()
