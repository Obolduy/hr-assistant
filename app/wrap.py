import json
import time

from agents import FunctionTool
from agents.run_context import RunContextWrapper
from mcp.shared.exceptions import MCPError

from actions.contracts import BUSINESS_RULE_CODES
from app import audit, cards, permissions
from app.sessions import Session, pep_of
from core import db


def log_call(session: Session, name: str, args: dict, outcome: str, started: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "insert into tool_calls(trace_id, tool, args, outcome, latency_ms) values (%s, %s, %s, %s, %s)",
            (
                session.trace_id or None,
                name,
                json.dumps(args, ensure_ascii=False)[:400],
                outcome,
                int((time.perf_counter() - started) * 1000),
            ),
        )


def log_denied(session: Session, name: str, args: dict, detail: str) -> None:
    audit.append(
        session.user["sub"],
        name,
        "denied",
        trace_id=session.trace_id,
        session_id=session.session_id,
        args=args,
        detail=detail,
    )


async def _with_card(session: Session, name: str, args: dict, result: dict) -> dict:
    if name.startswith("prepare_") and result.get("error") in BUSINESS_RULE_CODES:
        audit.append(
            session.user["sub"],
            name,
            "rejected_by_contract",
            trace_id=session.trace_id,
            session_id=session.session_id,
            args=args,
            detail=result["error"],
        )
    if not name.startswith("prepare_") or not result.get("ok"):
        return result
    card = cards.create(session, result["action"], result["details"], result["view"])
    decision = await pep_of(session).prepare(card)
    if not decision.allowed:
        cards.settle(card, "denied")
        log_denied(session, card.action, card.details, f"pdp Prepare {decision.reason}")
        hint = (
            "скажи, что изменения временно недоступны: не работает проверка безопасности; предложи позвать кадровика"
            if decision.reason == "guard_not_ok"
            else "честно скажи, что изменение недоступно"
        )
        return {"card_denied": True, "reason": decision.reason, "next": hint}
    session.clarifications = 0
    return {
        "card_created": True,
        "card": card.view,
        "next": 'перескажи карточку пользователю и спроси "да" или "нет"; исполнить сам ты не можешь',
    }


def wrap_mcp_tool(session: Session, name: str) -> FunctionTool:
    resource = session.pool.resource_of(name)

    async def invoke(ctx: RunContextWrapper, input_json: str) -> str:
        started = time.perf_counter()
        try:
            args = json.loads(input_json) if input_json and input_json.strip() else {}
        except ValueError:
            log_call(session, name, {}, "bad_arguments", started)
            return json.dumps({"error": "bad_arguments", "detail": "аргументы не JSON, повтори вызов по схеме"})
        decision = permissions.admit(session.allowlist, name, args)
        if not decision.allowed:
            log_call(session, name, args, f"denied:{decision.reason}"[:60], started)
            log_denied(session, name, args, f"barrier=2 {decision.reason}")
            return json.dumps(
                {"error": "denied", "reason": decision.reason, "detail": "операция недоступна этому пользователю"},
                ensure_ascii=False,
            )
        try:
            result = await session.pool.call(resource, name, args)
        except MCPError as e:
            data = e.data if isinstance(e.data, dict) else {}
            result = {"error": e.message, **data}
        except Exception as e:
            result = {"error": "tool_failed", "detail": str(e)[:160]}
        log_call(session, name, args, result.get("error") or "ok", started)
        return json.dumps(await _with_card(session, name, args, result), ensure_ascii=False)

    return FunctionTool(
        name=name,
        description=session.pool.tool_description(name),
        params_json_schema=session.pool.tool_schema(name),
        on_invoke_tool=invoke,
    )


def wrap_tools(session: Session, names: list[str]) -> list[FunctionTool]:
    visible = set(permissions.visible_tools(session.allowlist, session.pool.tool_names()))
    return [wrap_mcp_tool(session, n) for n in names if n in visible]
