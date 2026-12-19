from psycopg.types.json import Jsonb

from core import db

OUTCOMES = (
    "executed",
    "duplicate_suppressed",
    "rejected_by_user",
    "rejected_by_contract",
    "expired",
    "escalated",
    "denied",
    "guardrail_unsafe",
    "guardrail_degraded",
    "server_limit",
    "error",
)


def _json(value):
    return None if value is None else Jsonb(value)


def append(
    who: str,
    what: str,
    outcome: str,
    *,
    trace_id: str | None = None,
    session_id: str | None = None,
    args: dict | None = None,
    before=None,
    after=None,
    idempotency_key: str | None = None,
    detail: str | None = None,
) -> None:
    if outcome not in OUTCOMES:
        raise ValueError(f"неизвестный исход: {outcome}")
    with db.connect() as conn:
        conn.execute(
            "insert into audit_log(trace_id, session_id, who, what, outcome, args, before, after, idempotency_key,"
            " detail) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                trace_id,
                session_id,
                who,
                what,
                outcome,
                _json(args),
                _json(before),
                _json(after),
                idempotency_key,
                detail,
            ),
        )


def tail(n: int = 20) -> list[dict]:
    return db.fetchall("select * from audit_log order by id desc limit %s", (n,))


def trace(trace_id: str) -> list[dict]:
    return db.fetchall(
        "select ts, 'turn' as source, login as event, message as detail from turns where trace_id = %s"
        " union all select ts, 'audit', what || ' → ' || outcome, coalesce(detail, '')"
        " from audit_log where trace_id = %s"
        " union all select ts, 'llm', agent || ' [' || provider || ']',"
        " input_tokens || '+' || output_tokens || ' ток., ' || latency_ms || ' мс'"
        " from llm_calls where trace_id = %s"
        " union all select ts, 'tool', tool || ' → ' || outcome, latency_ms || ' мс'"
        " from tool_calls where trace_id = %s"
        " order by ts",
        (trace_id, trace_id, trace_id, trace_id),
    )


def turn(session, message: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "insert into turns(trace_id, session_id, login, message) values (%s, %s, %s, %s)",
            (session.trace_id, session.session_id, session.login, message),
        )
