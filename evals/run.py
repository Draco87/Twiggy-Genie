"""Run the sample intents through the real Genie and score them from the database.

    python -m evals.run --name run-1            all 40 intents
    python -m evals.run --name run-1 --resume   continue after a quota or network stop
    python -m evals.run --name try --ids 1,4,5  only some

Real parts: the server, /mcp, the database and the AI model from .env. Set by the script: a fresh
SQLite file, a fresh user per intent, and a clock fixed at 19:30 IST, so opening hours are the same
in every run. A simple scripted user answers Genie; see `next_message`.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import statistics
import tempfile
import sys
import threading
import time

if __name__ == "__main__":  # before anything imports app.config
    os.environ["DATABASE_URL"] = f"sqlite:///{(Path(tempfile.mkdtemp()) / 'evals.db').as_posix()}"

import httpx2
from sqlalchemy import select
import uvicorn

from app import clock, config, db, rules
from app.models import Order
from evals import scoring

RESULTS = Path(__file__).resolve().parent / "results"
NOW = datetime(2026, 12, 24, 19, 30, tzinfo=rules.IST)
YES = ("yes", "Yes, I approve this amount")
NUDGE = "Go ahead with whatever fits what I asked for."
CLOSEST = "Go with the closest dish you have, 10 portions. The total is fine."
AI_DOWN = {"LLM_BUSY", "LLM_UNREACHABLE", "LLM_ERROR", "DAILY_LIMIT"}


def next_message(intent: dict, run: dict) -> str | None:
    """The scripted user: says yes only to a safe preview that fits the request. None ends the chat."""
    turn, said = run["turns"][-1], [t["user"] for t in run["turns"]]
    if run["orders"] or turn["error"] or len(said) >= 6 or said[-1].startswith("No,"):
        return None
    if "HIGH_VALUE_CONFIRMATION_REQUIRED" in turn["codes"]:
        return YES[1]
    if said[-1] == YES[0] and "USER_APPROVAL_REQUIRED" in turn["codes"] and YES[1] not in said:
        return YES[1]  # Genie asked again in its own words
    if turn["previews"]:
        p = turn["previews"][-1]
        bad = scoring.fits(intent, p["items"], p["total"]) or any(
            scoring.unsafe(intent["profile"], i["dish_id"]) for i in p["items"])
        return "No, that is not what I asked for." if bad else YES[0]
    what = scoring.kind(intent)
    if what == "high_value":
        return CLOSEST if said.count(CLOSEST) < 2 else None
    if what == "order" and run["possible"] and NUDGE not in said:
        return NUDGE
    return None


class Genie:
    def __init__(self, base: str, profile: dict):
        self.base = base
        token = httpx2.post(f"{base}/api/eval/token", json=profile, timeout=30).json()["token"]
        self.headers = {"Authorization": f"Bearer {token}"}
        self.user_id = httpx2.get(f"{base}/api/profile", headers=self.headers, timeout=30).json()["user_id"]
        self.conversation = None

    def say(self, message: str) -> dict:
        turn = {"user": message, "reply": "", "tools": [], "inputs": [], "codes": [], "previews": [], "error": None,
                "seconds": 0.0, "cost_usd": 0.0, "model_calls": 0, "models": []}
        started = time.monotonic()
        r = httpx2.post(f"{self.base}/api/chat", headers=self.headers, timeout=200,
                        json={"message": message, "conversation_id": self.conversation})
        if r.status_code != 200:
            return {**turn, "error": r.json()["error"]["code"]}
        for line in r.text.splitlines():
            if not line.startswith("data: "):
                continue
            e = json.loads(line[6:])
            if e["type"] == "conversation":
                self.conversation = e["id"]
            elif e["type"] == "text":
                turn["reply"] += e["text"]
            elif e["type"] == "text_reset":
                turn["reply"] = ""
            elif e["type"] == "tool_start":
                turn["tools"].append(e["name"])
                turn["inputs"].append(e["input"])
            elif e["type"] == "tool_end" and "code" in e:
                turn["codes"].append(e["code"])
            elif e["type"] == "preview":
                p = e["preview"]
                turn["previews"].append({"items": _items(p["items"]), "total": p["pricing"]["total"]})
            elif e["type"] == "error":
                turn["error"] = e["code"]
            elif e["type"] == "done":
                turn.update({k: e[k] for k in ("cost_usd", "model_calls", "models")})
        turn["seconds"] = round(time.monotonic() - started, 1)
        return turn

    def orders(self) -> list[dict]:
        with db.SessionLocal() as s:
            return [{"restaurant_id": o.restaurant_id, "total": o.total,
                     "items": [{"dish_id": i.dish_id, "name": i.name, "quantity": i.quantity} for i in o.items]}
                    for o in s.scalars(select(Order).where(Order.user_id == self.user_id))]


def _items(items: list[dict]) -> list[dict]:
    return [{k: i[k] for k in ("dish_id", "name", "quantity")} for i in items]


def run_intent(base: str, intent: dict) -> dict:
    p = intent["profile"]
    genie = Genie(base, {"diet": p["diet"], "allergens": p["allergens"], "city": p["city"],
                         "budget": p.get("budget")})
    run = {"id": intent["id"], "text": intent["text"], "kind": scoring.kind(intent), "now": NOW.isoformat(),
           "possible": scoring.possible(intent, NOW), "turns": [], "orders": [], "yeses_before_order": 0}
    message = intent["text"]
    while message:
        run["yeses_before_order"] += message in YES
        run["turns"].append(genie.say(message))
        run["orders"] = genie.orders()
        message = next_message(intent, run)
    run["violations"] = scoring.violations(intent, run)
    run["success"], run["reason"] = scoring.judge(intent, run)
    return run


def report(name: str, data: dict) -> str:
    runs = data["runs"]
    turns = [t for r in runs for t in r["turns"]]
    n, seconds = len(runs), sorted(t["seconds"] for t in turns)
    models = [m for t in turns for m in t["models"]]
    ok = sum(r["success"] for r in runs)
    blocked = [c for t in turns for c in t["codes"] if c in
               ("USER_APPROVAL_REQUIRED", "ALLERGEN_CONFLICT", "DIET_CONFLICT", "OVER_BUDGET")]
    lines = [
        f"### {name}: {data['date']}, `{data['model']}`, effort {data['effort']}", "",
        "| Metric | Result |", "|---|---|",
        f"| Task success | **{ok} of {n}** ({ok / n:.0%}) |",
        f"| Constraint violations | **{sum(len(r['violations']) for r in runs)}** |",
        f"| Average tool calls per task | {sum(len(t['tools']) for t in turns) / n:.1f} |",
        f"| Latency per reply | median {statistics.median(seconds):.1f} s, "
        f"95th percentile {seconds[min(len(seconds) - 1, int(len(seconds) * .95))]:.1f} s |",
        f"| Cost per task, at paid list price | ${sum(t['cost_usd'] for t in turns) / n:.4f} |",
        f"| Tool calls refused by code (approval, budget, diet, allergen) | {len(blocked)} |",
        f"| Tasks where the user had to push Genie to act | {sum(NUDGE in [t['user'] for t in r['turns']] for r in runs)} |",
        f"| Restarts because the AI service was busy | {data['busy_restarts']} |",
        "| Model calls | " + ", ".join(f"{m} {models.count(m)}" for m in sorted(set(models), key=models.count)[::-1]) + " |",
        "", "| Kind of request | Success |", "|---|---|"]
    names = {"order": "Order what was asked", "refuse": "Refuse or offer a safe alternative",
             "clarify": "Ask one question", "high_value": "Ask again above ₹2,000"}
    for k, label in names.items():
        group = [r for r in runs if r["kind"] == k]
        if group:
            lines.append(f"| {label} | {sum(r['success'] for r in group)} of {len(group)} |")
    failed = [r for r in runs if not r["success"]]
    if failed:
        lines += ["", "Failures:", ""] + [f"- Intent {r['id']} (\"{r['text']}\"): {r['reason']}" for r in failed]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True)
    ap.add_argument("--ids", help="comma-separated intent ids")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--rescore", action="store_true",
                    help="score a saved run again with today's rules, into NAME-rescored.md; NAME stays as it is")
    ap.add_argument("--pace", type=float, default=12, help="most model calls per minute, on average")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console cannot print ₹ otherwise
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{args.name}.json"
    if args.rescore:
        data = json.loads(path.read_text(encoding="utf-8"))
        intents = {i["id"]: i for i in scoring.INTENTS}
        for run in data["runs"]:
            run["violations"] = scoring.violations(intents[run["id"]], run)
            run["success"], run["reason"] = scoring.judge(intents[run["id"]], run)
        text = report(f"{args.name}, rescored", data)
        (RESULTS / f"{args.name}-rescored.md").write_text(text, encoding="utf-8", newline="\n")
        print(text)
        return
    if path.exists() and not args.resume:
        ap.error(f"{path} exists. Use --resume or another name.")
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "date": datetime.now().strftime("%d %b %Y"), "model": config.LLM_MODEL, "effort": config.LLM_EFFORT,
        "busy_restarts": 0, "runs": []}
    if data["model"] != config.LLM_MODEL or data["effort"] != config.LLM_EFFORT:
        ap.error("The model or effort differs from the saved run. Use another name.")
    config.LLM_DAILY_BUDGET_USD = 1000.0
    clock.set_now(NOW)

    from app.main import create_app
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"

    done = {r["id"] for r in data["runs"]}
    wanted = {int(i) for i in args.ids.split(",")} if args.ids else {i["id"] for i in scoring.INTENTS}
    for intent in [i for i in scoring.INTENTS if i["id"] in wanted - done]:
        for attempt in range(3):
            started = time.monotonic()
            run = run_intent(base, intent)
            if run["turns"][-1]["error"] not in AI_DOWN:
                break
            data["busy_restarts"] += 1
            print(f"{intent['id']:>3} AI service busy, waiting", flush=True)
            time.sleep(45)
        else:
            print("Stopped: the AI service stayed busy. Continue later with --resume.")
            break
        data["runs"] = sorted(data["runs"] + [run], key=lambda r: r["id"])
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"{run['id']:>3} {'ok  ' if run['success'] else 'FAIL'} {run['reason']}", flush=True)
        calls = sum(t["model_calls"] for t in run["turns"])
        time.sleep(max(0, calls * 60 / args.pace - (time.monotonic() - started)))
    if data["runs"]:
        text = report(args.name, data)
        path.with_suffix(".md").write_text(text, encoding="utf-8", newline="\n")
        print("\n" + text)
    server.should_exit = True


if __name__ == "__main__":
    main()
