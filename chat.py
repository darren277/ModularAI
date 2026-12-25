"""Interactive ModularAI trial. Requires only Python 3 and the local services."""
import argparse
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

DEMO = "language-d03ca62d-a1aa-4750-9a17-14ad2faf1518"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=DEMO)
    parser.add_argument("--conversation")
    args = parser.parse_args()
    cid = args.conversation or str(uuid4())
    print("Workspace", args.workspace, "\nConversation", cid)
    print("Machine 42 and Press B are demo machines. /new /retry /details /quit")
    print("Example: Machine 42 is shaking. We have $100. What should we investigate first?")
    last = result = None
    pending = False
    while True:
        try:
            text = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if text == "/quit":
            return
        if text == "/details":
            print(json.dumps(dict(request=last, response=result), indent=2))
            continue
        if text == "/new":
            cid = str(uuid4())
            pending = False
            last = result = None
            print("Conversation", cid)
            continue
        if not text:
            continue
        if text == "/retry":
            if not last:
                print("No previous turn.")
                continue
        elif pending:
            print("Use /retry to finish the pending turn.")
            continue
        elif text.startswith("/"):
            print("Commands: /new /retry /details /quit")
            continue
        else:
            last = dict(workspace_id=args.workspace, conversation_id=cid,
                        request_id=str(uuid4()), text=text)
            result = None
        req = Request("http://127.0.0.1:18082/ask", json.dumps(last).encode(),
                      {"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=180) as response:
                result = json.load(response)
        except HTTPError as exc:
            print(exc.code, exc.read().decode()[:500])
            continue
        except (OSError, ValueError) as exc:
            print(exc, "Use /retry to reuse the same request ID.")
            continue
        pending = result["status"] == "pending"
        if result["status"] == "asking" and result.get("explanation"):
            print("ModularAI>", result["explanation"])
        print("ModularAI>", result.get("question") or result.get("explanation") or
              ("Waiting for " + result["waiting_for"] + ". Type /retry." if pending else
               " ".join(str(result.get(k, "")) for k in ("status", "entity", "effect", "reason"))))
        if result.get("plan_id"):
            print("Plan", result["plan_id"])
        for row in result.get("records", []):
            print("Plan", row["plan_id"], "Outcome", row["outcome_id"] or "unreported")


if __name__ == "__main__":
    main()
