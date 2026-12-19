from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from core import db

RETRYABLE = ("service_unavailable",)
SUCCESS = ("executed", "duplicate")


@dataclass
class Stored:
    duplicate: bool
    result: dict
    attempts: int = 0


async def with_one_retry(fn: Callable[[], Awaitable[dict]]) -> tuple[dict, int]:
    result = await fn()
    if result.get("outcome") not in RETRYABLE:
        return result, 1
    return await fn(), 2


async def execute(key: str, employee_id: str, action: str, fn: Callable[[], Awaitable[dict]]) -> Stored:
    with db.connect() as conn:
        reserved = conn.execute(
            "insert into idempotency(key, employee_id, action) values (%s, %s, %s) on conflict (key) do nothing",
            (key, employee_id, action),
        ).rowcount
    if not reserved:
        row = db.fetchone("select result from idempotency where key = %s", (key,))
        return Stored(duplicate=True, result=row["result"] or {"outcome": "in_progress"})

    result, attempts = await with_one_retry(fn)
    if result.get("outcome") not in SUCCESS:
        with db.connect() as conn:
            conn.execute("delete from idempotency where key = %s", (key,))
        return Stored(duplicate=False, result=result, attempts=attempts)
    with db.connect() as conn:
        conn.execute("update idempotency set result = %s where key = %s", (Jsonb(result), key))
    return Stored(duplicate=False, result=result, attempts=attempts)
