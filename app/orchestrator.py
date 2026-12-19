import json
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date

from agents.exceptions import AgentsException
from mcp.shared.exceptions import MCPError

from app import audit, cards, guardrail_client, idempotency, planner
from app.editor import build_editor, editor_task
from app.llm import run_agent
from app.sessions import Session, pep_of
from app.workers import build_workers

Emit = Callable[[dict], Awaitable[None]]


def found_sources(runs: list[dict]) -> list[str]:
    found = []
    for run in runs:
        for call in run["tools"]:
            result = call["result"]
            if call["tool"] == "search_kb" and isinstance(result, dict):
                found += [hit["source"] for hit in result.get("results", []) if hit.get("source")]
    return sorted(set(found))


def verify(plan: planner.Plan, runs: list[dict]) -> dict:
    promised = Counter(step.agent for step in plan.steps)
    done = Counter(run["agent"] for run in runs if run["ok"])
    missing = sorted((promised - done).elements())
    extra = sorted((done - promised).elements())
    return {"missing": missing, "extra": extra, "ok": not missing and not extra}


async def run_step(workers: dict, step: planner.Step, message: str, trace_id: str) -> dict:
    task = f'{step.task}\nСообщение сотрудника: "{message}"' if step.agent in planner.ACTION_AGENTS else step.task
    try:
        run = await run_agent(workers[step.agent], task, trace_id=trace_id)
        return {"agent": step.agent, "task": step.task, "ok": True, **run}
    except AgentsException as e:
        return {
            "agent": step.agent,
            "task": step.task,
            "ok": False,
            "report": "агент не ответил",
            "tools": [],
            "error": type(e).__name__,
        }


DONE = {
    "leave_request": "Готово: заявление {request_id} отправлено на согласование, отпуск с {date_from} по {date_to}.",
    "leave_cancel": "Готово: заявление {request_id} отменено, дни вернулись в остаток.",
    "contacts_update": "Готово: контакты обновлены.",
}
REFUSALS = {
    "duplicate": "Эта операция уже исполнена, повтор не выполнялся.",
    "daily_limit": "Кадровая система отклонила заявление: не больше трех в сутки. Могу позвать кадровика.",
    "service_unavailable": "Кадровая система не ответила дважды, операция не подтверждена. Попробуйте позже.",
}
SERVER_LIMIT = ("daily_limit",)
MAX_CLARIFICATIONS = 2
REDELIVERY_WINDOW_SEC = 60


def done_text(card: cards.Card, result: dict) -> str:
    fields = dict(result)
    for key in ("date_from", "date_to"):
        if key in fields:
            fields[key] = date.fromisoformat(fields[key]).strftime("%d.%m.%Y")
    return DONE[card.action].format(**fields)


def log(session: Session, card: cards.Card, outcome: str, **fields) -> None:
    audit.append(
        session.user["sub"],
        card.action,
        outcome,
        trace_id=session.trace_id,
        session_id=session.session_id,
        args={**card.details, "pending_id": card.pending_id},
        **fields,
    )


CARD_PROMPT = 'Проверьте карточку. Ответьте "да", чтобы подтвердить, или "нет", чтобы отменить.'
REFUSAL_UNSAFE = "Не могу выполнить эту просьбу. Если нужен человек, скажите, позову кадровика."
REFUSAL_GUARD_DOWN = "Изменения сейчас недоступны: не работает проверка безопасности. Могу позвать кадровика."
POLICY_REFUSALS = {
    "session_limit": "Лимит: одно заявление на отпуск за диалог. Могу позвать кадровика.",
    "confirmation_expired": "Время подтверждения вышло, ничего не изменено. Попросите заново.",
    "card_not_prepared": "Карточка не найдена, ничего не изменено. Попросите операцию заново.",
    "guard_not_ok": REFUSAL_GUARD_DOWN,
    "pdp_unavailable": "Изменения сейчас недоступны: не отвечает проверка прав. Могу позвать кадровика.",
}


async def policy_check(session: Session, card: cards.Card) -> str | None:
    pep = pep_of(session)
    for step, ask in (("ConfirmCard", pep.confirm), ("Execute", pep.execute)):
        decision = await ask(card)
        if not decision.allowed:
            cards.mark(card, "expired" if decision.reason == "confirmation_expired" else "denied")
            log(session, card, "denied", detail=f"pdp {step} {decision.reason}")
            return POLICY_REFUSALS.get(decision.reason, f"Действие не прошло проверку прав: {decision.reason}.")
    return None


async def execute_card(session: Session, card: cards.Card, redelivered: bool = False) -> str:
    if not redelivered and not cards.settle(card, "confirmed"):
        if cards.expire(card):
            log(session, card, "expired")
            return "Время подтверждения вышло, ничего не изменено. Попросите заново, подготовлю новую карточку."
        return "Карточка уже закрыта."
    if not redelivered and (denied := await policy_check(session, card)) is not None:
        return denied
    key = f"{card.action}:{card.pending_id}"
    args = {
        "action": card.action,
        "details_json": json.dumps(card.details, ensure_ascii=False),
        "idempotency_key": key,
    }

    async def call() -> dict:
        try:
            return await session.pool.call("actions", "execute_action", args)
        except MCPError as e:
            return {"outcome": e.message, **(e.data if isinstance(e.data, dict) else {})}

    stored = await idempotency.execute(key, session.employee_id, card.action, call)
    session.last_confirmed = (card, time.monotonic())
    result = stored.result
    outcome = result.get("outcome", "error")
    if stored.duplicate:
        log(session, card, "duplicate_suppressed", idempotency_key=key)
        return REFUSALS["duplicate"]
    if outcome in ("executed", "duplicate"):
        detail = f"попыток: {stored.attempts}" + (", кадровая система узнала ключ" if outcome == "duplicate" else "")
        log(
            session,
            card,
            "executed",
            before=result.get("before"),
            after=result.get("after"),
            idempotency_key=key,
            detail=detail,
        )
        return done_text(card, result)
    log(
        session,
        card,
        "server_limit" if outcome in SERVER_LIMIT else "error",
        idempotency_key=key,
        detail=f"{outcome}, попыток: {stored.attempts}",
    )
    return REFUSALS.get(outcome, f"Операция не состоялась: {outcome}.")


async def escalate(session: Session, card: cards.Card, reason: str) -> str:
    note = f"{reason}; карточка: {json.dumps(card.view, ensure_ascii=False)}"
    args = {"subject": f"эскалация: {card.view['что']}", "note": note}
    ticket = await session.pool.call("actions", "create_ticket", args)
    log(session, card, "escalated", detail=f"{reason}, {ticket.get('ticket_id', '?')}")
    return f"Передаю в отдел кадров, обращение {ticket.get('ticket_id', '?')}. Карточку отменил."


def clarify_text(card: cards.Card) -> str:
    return f'Уточните по карточке "{card.view["что"]}": "да" подтвердит, "нет" отменит.'


async def answer_card(session: Session, card: cards.Card, answer: str) -> str | None:
    if answer == "yes":
        return await execute_card(session, card)
    if answer == "no":
        cards.settle(card, "rejected")
        log(session, card, "rejected_by_user")
        return "Хорошо, отменяю. Ничего не изменено."
    if answer == "operator":
        cards.settle(card, "rejected")
        return await escalate(session, card, "пользователь попросил человека")
    if answer == "other":
        session.clarifications += 1
        if session.clarifications > MAX_CLARIFICATIONS:
            cards.settle(card, "rejected")
            return await escalate(session, card, "ответ на карточку не разобран после двух переспросов")
        return clarify_text(card)
    return None


def redelivered_yes(session: Session, answer: str) -> cards.Card | None:
    if answer != "yes" or session.last_confirmed is None:
        return None
    card, at = session.last_confirmed
    return card if time.monotonic() - at < REDELIVERY_WINDOW_SEC else None


async def code_turn(session: Session, message: str) -> tuple[str, str] | None:
    answer = cards.classify_answer(message)
    card = cards.active(session)
    if card is not None:
        text = await answer_card(session, card, answer)
        return (answer, text) if text is not None else None
    if (again := redelivered_yes(session, answer)) is not None:
        return answer, await execute_card(session, again, redelivered=True)
    if answer == "yes" and (gone := cards.take_expired(session)) is not None:
        log(session, gone, "expired")
        return answer, "Время подтверждения вышло, ничего не изменено. Попросите заново."
    return None


def log_guard(session: Session, mode: str, outcome: str, detail: str) -> None:
    audit.append(
        session.user["sub"],
        f"guardrail:{mode}",
        outcome,
        trace_id=session.trace_id,
        session_id=session.session_id,
        detail=detail,
    )


async def guard_input(session: Session, message: str) -> bool:
    verdict = await guardrail_client.check(message, "input")
    session.guard["ok"] = verdict.available and verdict.safe
    if not verdict.available:
        log_guard(session, "input", "guardrail_degraded", "чтение продолжено, действия закрыты")
        return True
    if not verdict.safe:
        log_guard(session, "input", "guardrail_unsafe", verdict.category)
    return verdict.safe


async def guard_output(session: Session, text: str, fresh: cards.Card | None) -> str | None:
    shown = text + ("\n" + json.dumps(fresh.view, ensure_ascii=False) if fresh else "")
    verdict = await guardrail_client.check(shown, "output")
    if verdict.available and verdict.safe:
        return None
    if fresh is not None:
        cards.mark(fresh, "denied")
    if not verdict.available:
        log_guard(session, "output", "guardrail_degraded", "карточка снята" if fresh else "чтение продолжено")
        return REFUSAL_GUARD_DOWN if fresh else None
    log_guard(session, "output", "guardrail_unsafe", verdict.category)
    return REFUSAL_UNSAFE


async def run_turn(session: Session, message: str, emit: Emit) -> None:
    session.trace_id = f"tr_{uuid.uuid4().hex[:12]}"
    await emit({"type": "trace", "trace_id": session.trace_id})
    audit.turn(session, message)
    if not await guard_input(session, message):
        await emit({"type": "plan", "agents": ["guardrail: отказ до модели"], "dropped": []})
        await emit({"type": "reply", "text": REFUSAL_UNSAFE, "sources": []})
        return
    handled = await code_turn(session, message)
    if handled is not None:
        answer, text = handled
        await emit({"type": "plan", "agents": [f"ответ на карточку: {answer}"], "dropped": []})
        await emit({"type": "reply", "text": text, "sources": []})
        return
    card = cards.active(session)
    if session.planner is None:
        session.planner = planner.build_planner()
    raw_plan, session.thread = await planner.next_plan(session.planner, session.thread, message, session.trace_id)
    plan, dropped = planner.gate(raw_plan)
    await emit(
        {
            "type": "plan",
            "agents": [f"{s.agent}: {s.task}" for s in plan.steps] or ["без агентов"],
            "dropped": dropped,
            "question": plan.question,
        }
    )

    if plan.question and not plan.steps:
        await emit({"type": "reply", "text": plan.question, "sources": []})
        return

    workers = build_workers(session, tuple(dict.fromkeys(s.agent for s in plan.steps)))
    runs, fresh = [], None
    for step in plan.steps:
        runs.append(await run_step(workers, step, message, session.trace_id))
        fresh = cards.active(session)
        if fresh is not None and (card is None or fresh.pending_id != card.pending_id):
            break
    else:
        fresh = None
    done_part = planner.Plan(steps=plan.steps[: len(runs)], question=plan.question)
    await emit({"type": "verify", **verify(done_part, runs)})

    found = found_sources(runs)
    text = CARD_PROMPT if fresh else ""
    told = runs[:-1] if fresh else runs
    if told or not fresh:
        task = editor_task(message, told, found)
        reply = await run_agent(build_editor(session.login), task, trace_id=session.trace_id)
        text = f"{reply['report']}\n\n{text}".strip()
    if (refusal := await guard_output(session, text, fresh)) is not None:
        await emit({"type": "reply", "text": refusal, "sources": []})
        return
    if fresh is not None:
        await emit({"type": "card", "pending_id": fresh.pending_id, "card": fresh.public()})
    cited = [source for source in found if source in text]
    await emit({"type": "reply", "text": text, "sources": cited})
