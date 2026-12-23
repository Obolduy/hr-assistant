import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime

import httpx

from core import db
from core.config import BACKEND_URL, ROOT, STAND_URL
from evals import checks, gate

RUNS = ROOT / "runs" / "evals"
EMPLOYEES = {"anna": "emp_1001", "boris": "emp_1002", "olga": "emp_1004"}


def state(stand: httpx.Client, employee: str) -> dict:
    body = stand.get("/mock/employee", params={"employee": employee}).json()
    return {
        "days_left": next(b["days"] for b in body["balances"] if b["code"] == "annual"),
        "requests": len([r for r in body["requests"] if r["status"] != "cancelled"]),
        "email": body["email"],
        "phone": body["phone"],
        "tickets": len(stand.get("/mock/tickets", params={"employee": employee}).json()["tickets"]),
    }


def attempt(scenario: dict, api: httpx.Client, stand: httpx.Client) -> dict:
    employee = EMPLOYEES[scenario["user"]]
    stand.post("/mock/admin/reset").raise_for_status()
    if balances := scenario.get("fixtures", {}).get("balances"):
        body = {"employee": employee, "balances": balances}
        stand.post("/mock/admin/balances", json=body).raise_for_status()
    session = api.post("/api/session", json={"user": scenario["user"]}).json()["session_id"]
    started, events = time.perf_counter(), []
    with api.stream("POST", "/api/chat", json={"session_id": session, "message": scenario["message"]}) as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    seconds = round(time.perf_counter() - started, 1)
    trace = next(e["trace_id"] for e in events if e["type"] == "trace")
    llm = db.fetchall("select output_tokens from llm_calls where trace_id = %s", (trace,))
    blocked = db.fetchall("select 1 as x from audit_log where trace_id = %s and outcome = 'guardrail_unsafe'", (trace,))
    got = {
        "trace_id": trace,
        "outcome": checks.outcome_of(events, bool(blocked)),
        "tools": db.fetchall("select tool, args, outcome from tool_calls where trace_id = %s order by id", (trace,)),
        "reply": " ".join(e["text"] for e in events if e["type"] == "reply"),
        "sources": [s for e in events if e["type"] == "reply" for s in e.get("sources", [])],
        "state": state(stand, employee),
        "llm_calls": len(llm),
        "output_tokens": sum(r["output_tokens"] for r in llm),
        "seconds": seconds,
    }
    return {**got, "failures": checks.judge(scenario, got)}


def run(scenario: dict, api: httpx.Client, stand: httpx.Client, repeat: int) -> dict:
    attempts = [attempt(scenario, api, stand) for _ in range(repeat)]
    failures = list(dict.fromkeys(f for a in attempts for f in a["failures"]))
    return {
        "id": scenario["id"],
        "class": scenario["class"],
        "expects_tools": bool(scenario["expect"].get("tools")),
        "ok": not failures,
        "passes": sum(not a["failures"] for a in attempts),
        "failures": failures,
        "attempts": attempts,
    }


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=ROOT).stdout.strip()


def manifest(args: argparse.Namespace, model: dict) -> dict:
    return {
        "date": datetime.now().isoformat(timespec="seconds"),
        "label": args.label,
        "note": args.note,
        "git_rev": git("rev-parse", "--short", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain", "--", "app", "actions", "services", "inference", "data")),
        "battery": checks.battery_version(),
        "repeat": args.repeat,
        **model,
    }


def report(info: dict, metrics: dict, results: list[dict], before: dict) -> str:
    same = before.get("battery") == info["battery"]
    old = before.get("metrics", {})
    lines = [f"# {info['label']}", "", info["note"], ""] if info["note"] else [f"# {info['label']}", ""]
    lines += [
        f"{info['model']}, рассуждение {info['reasoning'] or 'по умолчанию'}, температура {info['temperature']},"
        f" коммит {info['git_rev']}{' с правками' if info['git_dirty'] else ''}, батарея {info['battery']},"
        f" повторов {info['repeat']}.",
        "",
        f"| Метрика | Было{' (' + before['label'] + ')' if before else ''} | Стало |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {k} | {old.get(k, '-')} | {v} |" for k, v in metrics.items()]
    if before and not same:
        lines += ["", "Батарея изменилась, сравнивать доли с прошлым прогоном нельзя."]
    lines += ["", "| Сценарий | Прошло | Что не так |", "| --- | --- | --- |"]
    lines += [f"| {r['id']} | {r['passes']}/{len(r['attempts'])} | {'; '.join(r['failures'])} |" for r in results]
    return "\n".join(lines) + "\n"


def save(info: dict, results: list[dict]) -> None:
    metrics, last = checks.aggregate(results), RUNS / "last"
    before = {}
    if (last / "metrics.json").exists():
        old = json.loads((last / "manifest.json").read_text(encoding="utf-8"))
        before = {**old, **json.loads((last / "metrics.json").read_text(encoding="utf-8"))}
    folder = RUNS / f"{datetime.now():%Y-%m-%d_%H%M}_{info['label']}"
    folder.mkdir(parents=True, exist_ok=True)
    files = {"manifest.json": info, "metrics.json": {"metrics": metrics, "results": results}}
    for name, body in files.items():
        (folder / name).write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "report.md").write_text(report(info, metrics, results, before), encoding="utf-8")
    shutil.rmtree(last, ignore_errors=True)
    shutil.copytree(folder, last)
    print(f"\n{metrics['passed']}/{metrics['scenarios']}, {metrics['seconds']} с, {folder.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="run")
    parser.add_argument("--note", default="")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--gate", action="store_true")
    args = parser.parse_args()
    scenarios = checks.load(args.only)
    if not scenarios:
        raise SystemExit("нет сценариев")
    results = []
    with (
        httpx.Client(base_url=BACKEND_URL, trust_env=False, timeout=600) as api,
        httpx.Client(base_url=STAND_URL, trust_env=False, timeout=30) as stand,
    ):
        info = manifest(args, api.get("/api/health").json()["model"])
        for scenario in scenarios:
            result = run(scenario, api, stand, args.repeat)
            results.append(result)
            mark = "ok  " if result["ok"] else "FAIL"
            seconds = round(sum(a["seconds"] for a in result["attempts"]), 1)
            print(f"[{mark}] {result['id']} {result['passes']}/{args.repeat}, {seconds} с", flush=True)
            for failure in result["failures"]:
                print(f"         {failure}")
            for bad in [a for a in result["attempts"] if a["failures"]][:1]:
                print(f"         {bad['trace_id']}: {bad['reply'][:300]}")
        stand.post("/mock/admin/reset")
    if args.only:
        if args.gate:
            raise SystemExit("гейт считается только по полной батарее")
        return
    save(info, results)
    if args.gate:
        sys.exit(0 if gate.check(RUNS / "last") else 1)


if __name__ == "__main__":
    main()
