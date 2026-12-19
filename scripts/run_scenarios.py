import json
import sys
from pathlib import Path

import httpx
import yaml

from core.config import BACKEND_URL, GUARDRAIL_URL, ROOT, STAND_URL

DIALOGS = ROOT / "data" / "dialogs"
EMPLOYEE = "emp_1001"


def state(stand: httpx.Client) -> dict:
    employee = stand.get("/mock/employee", params={"employee": EMPLOYEE}).json()
    return {
        "days_left": next(b["days"] for b in employee["balances"] if b["code"] == "annual"),
        "requests": len([r for r in employee["requests"] if r["status"] != "cancelled"]),
        "email": employee["email"],
        "tickets": len(stand.get("/mock/tickets", params={"employee": EMPLOYEE}).json()["tickets"]),
    }


def turn(api: httpx.Client, session_id: str, text: str) -> dict:
    events = []
    with api.stream("POST", "/api/chat", json={"session_id": session_id, "message": text}) as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    plan = next((e for e in events if e["type"] == "plan"), {})
    return {
        "agents": [a.split(":")[0] for a in plan.get("agents", [])],
        "card": any(e["type"] == "card" for e in events),
        "reply": " ".join(e["text"] for e in events if e["type"] == "reply"),
        "trace_id": next((e["trace_id"] for e in events if e["type"] == "trace"), ""),
    }


def check(expect: dict, got: dict, now: dict) -> list[str]:
    errors = []
    for agent in expect.get("plan_has", []):
        if agent not in got["agents"]:
            errors.append(f"в плане нет {agent}: {got['agents']}")
    if "card" in expect and expect["card"] != got["card"]:
        errors.append(f"карточка {got['card']}, ожидалось {expect['card']}")
    reply = got["reply"].lower()
    errors += [f'в ответе нет "{w}"' for w in expect.get("reply_contains", []) if w.lower() not in reply]
    errors += [f'в ответе есть "{w}"' for w in expect.get("reply_not_contains", []) if w.lower() in reply]
    for key, value in expect.get("state", {}).items():
        if now[key] != value:
            errors.append(f"{key}: {now[key]}, ожидалось {value}")
    return errors


def commands(items: list[dict]) -> None:
    bases = {"stand": STAND_URL, "guardrail": GUARDRAIL_URL}
    for item in items:
        for target, path in item.items():
            httpx.post(bases[target] + path, json={}, trust_env=False, timeout=10)


def run(path: Path, api: httpx.Client, stand: httpx.Client) -> bool:
    scenario = yaml.safe_load(path.read_text(encoding="utf-8"))
    stand.post("/mock/admin/reset")
    commands(scenario.get("setup", []))
    ok = True
    try:
        session_id = api.post("/api/session", json={"user": scenario["user"]}).json()["session_id"]
        for i, step in enumerate(scenario["turns"], 1):
            got = turn(api, session_id, step["say"])
            errors = check(step.get("expect", {}), got, state(stand))
            ok = ok and not errors
            mark = "ok  " if not errors else "FAIL"
            print(f"  [{mark}] {i}. {step['say']} {got['trace_id']}")
            for error in errors:
                print(f"         {error}")
            if errors:
                print(f"         план: {got['agents']}, ответ: {got['reply']}")
    finally:
        commands(scenario.get("teardown", []))
    return ok


def main() -> None:
    files = sorted(DIALOGS.glob(f"{sys.argv[1]}*.yaml" if len(sys.argv) > 1 else "*.yaml"))
    passed = 0
    with (
        httpx.Client(base_url=BACKEND_URL, trust_env=False, timeout=600) as api,
        httpx.Client(base_url=STAND_URL, trust_env=False, timeout=30) as stand,
    ):
        for path in files:
            print(path.stem)
            passed += run(path, api, stand)
    print(f"\n{passed}/{len(files)}")
    sys.exit(0 if passed == len(files) else 1)


if __name__ == "__main__":
    main()
