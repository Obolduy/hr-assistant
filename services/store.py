import secrets
from datetime import date

from psycopg.types.json import Jsonb

from core import config, db

ACTIVE = ("submitted", "approved")


def _iso(row: dict) -> dict:
    return {k: v.isoformat() if isinstance(v, date) else v for k, v in row.items()}


def employee(employee_id: str) -> dict | None:
    return db.fetchone(
        "select e.*, m.full_name as manager from employees e left join employees m on m.id = e.manager_id"
        " where e.id = %s",
        (employee_id,),
    )


def leave_types() -> list[dict]:
    return db.fetchall("select code, name, paid, notice_days from leave_types order by code")


def leave(employee_id: str) -> dict:
    balances = db.fetchall(
        "select t.code, t.name, b.days from leave_balances b join leave_types t on t.code = b.type_code"
        " where b.employee_id = %s order by t.code",
        (employee_id,),
    )
    requests = db.fetchall(
        "select r.id, r.type_code, t.name as type, r.date_from, r.date_to, r.days, r.status"
        " from leave_requests r join leave_types t on t.code = r.type_code"
        " where r.employee_id = %s order by r.date_from",
        (employee_id,),
    )
    return {"balances": balances, "requests": [_iso(r) for r in requests]}


def team_leave(manager_id: str) -> list[dict]:
    rows = db.fetchall(
        "select e.full_name, t.name as type, r.date_from, r.date_to, r.days, r.status from leave_requests r"
        " join employees e on e.id = r.employee_id join leave_types t on t.code = r.type_code"
        " where e.manager_id = %s and r.status = any(%s) order by r.date_from",
        (manager_id, list(ACTIVE)),
    )
    return [_iso(r) for r in rows]


def payslip(employee_id: str, period: str | None = None) -> dict:
    rows = db.fetchall(
        "select period, label, amount_kop from payslip_lines"
        " where employee_id = %s and (%s::text is null or period = %s) order by period desc, id",
        (employee_id, period, period),
    )
    months: dict[str, dict] = {}
    for row in rows:
        month = months.setdefault(row["period"], {"period": row["period"], "lines": [], "to_pay_kop": 0})
        month["lines"].append({"label": row["label"], "amount_kop": row["amount_kop"]})
        month["to_pay_kop"] += row["amount_kop"]
    return {"payslips": list(months.values())}


def _check(conn, employee_id: str, type_code: str, raw_from: str, raw_to: str) -> dict:
    kind = conn.execute("select code, name, notice_days from leave_types where code = %s", (type_code,)).fetchone()
    if kind is None:
        available = [r["code"] for r in conn.execute("select code from leave_types order by code")]
        return {"outcome": "unknown_leave_type", "available": available}
    try:
        start, end = date.fromisoformat(raw_from), date.fromisoformat(raw_to)
    except (TypeError, ValueError):
        return {"outcome": "bad_dates", "example": "2027-01-18"}
    today = config.today()
    if end < start or start <= today:
        return {"outcome": "bad_dates", "today": today.isoformat(), "example": "2027-01-18"}
    if (start - today).days < kind["notice_days"]:
        return {"outcome": "too_late_notice", "notice_days": kind["notice_days"], "today": today.isoformat()}
    balance = conn.execute(
        "select days from leave_balances where employee_id = %s and type_code = %s for update",
        (employee_id, type_code),
    ).fetchone()
    if balance is None:
        return {"outcome": "not_found"}
    holidays = conn.execute("select count(*) as n from holidays where day between %s and %s", (start, end)).fetchone()[
        "n"
    ]
    days = (end - start).days + 1 - holidays
    if days < 1:
        return {"outcome": "bad_dates", "detail": "весь период выпадает на праздники"}
    busy = conn.execute(
        "select id, date_from, date_to from leave_requests where employee_id = %s and status = any(%s)"
        " and date_from <= %s and date_to >= %s",
        (employee_id, list(ACTIVE), end, start),
    ).fetchone()
    if busy is not None:
        return {"outcome": "dates_overlap", "busy": _iso(busy)}
    if days > balance["days"]:
        return {"outcome": "not_enough_days", "days_left": balance["days"], "days_requested": days}
    return {
        "outcome": "ok",
        "type": kind["name"],
        "days": days,
        "holidays": holidays,
        "before": {"days_left": balance["days"]},
        "after": {"days_left": balance["days"] - days},
    }


def check_leave(employee_id: str, type_code: str, date_from: str, date_to: str) -> dict:
    with db.connect() as conn:
        return _check(conn, employee_id, type_code, date_from, date_to)


def submit_leave(employee_id: str, type_code: str, date_from: str, date_to: str, idempotency_key: str) -> dict:
    if not idempotency_key:
        return {"outcome": "idempotency_key_required"}
    with db.connect() as conn:
        conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (employee_id,))
        known = conn.execute(
            "select employee_id, result from hr_operations where idempotency_key = %s", (idempotency_key,)
        ).fetchone()
        if known and known["employee_id"] != employee_id:
            return {"outcome": "idempotency_key_reused"}
        if known:
            return {**known["result"], "outcome": "duplicate"}
        checked = _check(conn, employee_id, type_code, date_from, date_to)
        if checked["outcome"] != "ok":
            return checked
        submitted = conn.execute(
            "select count(*) as n from leave_submissions where employee_id = %s and created_at::date = current_date",
            (employee_id,),
        ).fetchone()["n"]
        if submitted >= config.DAILY_LEAVE_LIMIT:
            return {"outcome": "daily_limit", "limit": config.DAILY_LEAVE_LIMIT}
        request_id = f"lr_{secrets.token_hex(3)}"
        conn.execute(
            "insert into leave_requests(id, employee_id, type_code, date_from, date_to, days, status)"
            " values (%s, %s, %s, %s, %s, %s, 'submitted')",
            (request_id, employee_id, type_code, date_from, date_to, checked["days"]),
        )
        conn.execute(
            "update leave_balances set days = days - %s where employee_id = %s and type_code = %s",
            (checked["days"], employee_id, type_code),
        )
        conn.execute(
            "insert into leave_submissions(employee_id, idempotency_key) values (%s, %s)",
            (employee_id, idempotency_key),
        )
        result = {k: checked[k] for k in ("type", "days", "before", "after")} | {
            "request_id": request_id,
            "date_from": date_from,
            "date_to": date_to,
        }
        conn.execute(
            "insert into hr_operations(idempotency_key, employee_id, result) values (%s, %s, %s)",
            (idempotency_key, employee_id, Jsonb(result)),
        )
    return {"outcome": "executed", **result}


def cancel_leave(employee_id: str, request_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "select id, type_code, date_from, days, status from leave_requests"
            " where id = %s and employee_id = %s for update",
            (request_id, employee_id),
        ).fetchone()
        if row is None:
            return {"outcome": "unknown_request"}
        if row["status"] == "cancelled":
            return {"outcome": "already_cancelled", "request_id": request_id}
        if row["date_from"] <= config.today():
            return {"outcome": "already_started", "request_id": request_id}
        conn.execute("update leave_requests set status = 'cancelled' where id = %s", (request_id,))
        after = conn.execute(
            "update leave_balances set days = days + %s where employee_id = %s and type_code = %s returning days",
            (row["days"], employee_id, row["type_code"]),
        ).fetchone()["days"]
    return {
        "outcome": "executed",
        "request_id": request_id,
        "before": {"status": row["status"], "days_left": after - row["days"]},
        "after": {"status": "cancelled", "days_left": after},
    }


def set_contacts(employee_id: str, email: str | None, phone: str | None) -> dict:
    with db.connect() as conn:
        before = conn.execute("select email, phone from employees where id = %s for update", (employee_id,)).fetchone()
        if before is None:
            return {"outcome": "not_found"}
        after = conn.execute(
            "update employees set email = coalesce(%s, email), phone = coalesce(%s, phone)"
            " where id = %s returning email, phone",
            (email, phone, employee_id),
        ).fetchone()
    return {"outcome": "executed", "before": before, "after": after}


def create_ticket(employee_id: str, subject: str, note: str) -> dict:
    ticket_id = f"t_{secrets.token_hex(3)}"
    with db.connect() as conn:
        conn.execute(
            "insert into tickets(id, employee_id, subject, note) values (%s, %s, %s, %s)",
            (ticket_id, employee_id, subject, note),
        )
    return {"ticket_id": ticket_id, "status": "open"}


def tickets(employee_id: str | None = None) -> list[dict]:
    return db.fetchall(
        "select id, employee_id, subject, note, status, to_char(created_at, 'YYYY-MM-DD HH24:MI') as created_at"
        " from tickets where %s::text is null or employee_id = %s order by created_at desc",
        (employee_id, employee_id),
    )


def set_daily_quota(employee_id: str, remaining: int) -> dict:
    used = max(0, config.DAILY_LEAVE_LIMIT - remaining)
    with db.connect() as conn:
        conn.execute(
            "delete from leave_submissions where employee_id = %s and created_at::date = current_date", (employee_id,)
        )
        for i in range(used):
            conn.execute(
                "insert into leave_submissions(employee_id, idempotency_key) values (%s, %s)",
                (employee_id, f"quota-{i}"),
            )
    return {"employee_id": employee_id, "remaining": config.DAILY_LEAVE_LIMIT - used}


def set_balances(employee_id: str, balances: dict[str, int]) -> dict:
    with db.connect() as conn:
        for code, days in balances.items():
            conn.execute(
                "update leave_balances set days = %s where employee_id = %s and type_code = %s",
                (days, employee_id, code),
            )
    return {"employee_id": employee_id, "balances": balances}


def user(login: str) -> dict | None:
    return db.fetchone("select login, sub, name, role, scopes, employee_id from users where login = %s", (login,))


def employee_of(sub: str) -> str | None:
    row = db.fetchone("select employee_id from users where sub = %s", (sub,))
    return row["employee_id"] if row else None


def search_kb(vector: list[float] | None, query: str, limit: int) -> list[dict]:
    if vector is not None:
        return db.fetchall(
            "select source, title, body from kb_chunks order by embedding <=> %s::vector limit %s",
            (str(vector), limit),
        )
    words = set(query.lower().split())
    rows = db.fetchall("select source, title, body from kb_chunks")
    rows.sort(key=lambda r: -sum(w in f"{r['title']} {r['body']}".lower() for w in words))
    return rows[:limit]
