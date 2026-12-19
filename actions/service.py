import json
from datetime import date

import httpx

from actions.contracts import ActionError, normalize_date, normalize_email, normalize_leave_type, normalize_phone
from core import config

ACTIONS = ("leave_request", "leave_cancel", "contacts_update")

REASONS = {
    "bad_dates": "даты не подходят: отпуск начинается позже сегодняшнего дня, конец не раньше начала",
    "too_late_notice": "заявление на ежегодный отпуск подают минимум за 14 дней до начала",
    "not_enough_days": "не хватает дней отпуска",
    "dates_overlap": "на эти даты уже есть отпуск",
}


async def _call(method: str, path: str, body: dict | None = None, params: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(base_url=config.STAND_URL, trust_env=False, timeout=10) as client:
            r = await client.request(method, path, json=body, params=params)
    except httpx.TransportError as e:
        raise ActionError("service_unavailable", "кадровая система не отвечает") from e
    if r.status_code >= 500:
        raise ActionError("service_unavailable", "кадровая система не отвечает")
    if r.status_code == 404:
        raise ActionError("unknown_employee", "сотрудник не найден")
    r.raise_for_status()
    return r.json()


async def _employee(employee: str) -> dict:
    return await _call("GET", "/mock/employee", params={"employee": employee})


def _ru(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m.%Y")


async def prepare_leave_request(employee: str, type_raw: str, from_raw: str, to_raw: str) -> dict:
    kind = normalize_leave_type(type_raw, (await _call("GET", "/mock/leave-types"))["leave_types"])
    details = {"type": kind["code"], "date_from": normalize_date(from_raw), "date_to": normalize_date(to_raw)}
    checked = await _call("POST", "/mock/leave/check", {"employee": employee, **details})
    if checked["outcome"] != "ok":
        code = checked.pop("outcome")
        raise ActionError(code, REASONS.get(code, code), **checked)
    view = {
        "что": "заявление на отпуск",
        "вид": kind["name"],
        "даты": f"{_ru(details['date_from'])} - {_ru(details['date_to'])}",
        "дней": str(checked["days"]),
        "остаток": f"{checked['before']['days_left']} → {checked['after']['days_left']}",
        "дальше": "заявление уйдет руководителю на согласование",
    }
    return {"action": "leave_request", "details": details, "view": view}


async def prepare_leave_cancel(employee: str, request_id: str) -> dict:
    requests = {r["id"]: r for r in (await _employee(employee))["requests"]}
    request = requests.get((request_id or "").strip())
    if request is None:
        raise ActionError("unknown_request", f'заявления "{request_id}" нет', available=list(requests))
    if request["status"] == "cancelled":
        raise ActionError("already_cancelled", "заявление уже отменено")
    if request["date_from"] <= config.today().isoformat():
        raise ActionError("already_started", "отпуск уже начался, отмену оформляет кадровик")
    view = {
        "что": "отмена заявления на отпуск",
        "заявление": request["id"],
        "вид": request["type"],
        "даты": f"{_ru(request['date_from'])} - {_ru(request['date_to'])}",
        "вернется дней": str(request["days"]),
    }
    return {"action": "leave_cancel", "details": {"request_id": request["id"]}, "view": view}


async def prepare_contacts_update(employee: str, email_raw: str | None, phone_raw: str | None) -> dict:
    current = await _employee(employee)
    email, phone = normalize_email(email_raw), normalize_phone(phone_raw)
    if email is None and phone is None:
        raise ActionError("nothing_to_update", "нет ни почты, ни телефона", example='email="name@example.ru"')
    details, view = {}, {"что": "смена контактов"}
    if email and email != current["email"]:
        details["email"], view["почта"] = email, f"{current['email']} → {email}"
    if phone and phone != current["phone"]:
        details["phone"], view["телефон"] = phone, f"{current['phone']} → {phone}"
    if not details:
        raise ActionError("same_contacts", "новые контакты совпадают с текущими")
    return {"action": "contacts_update", "details": details, "view": view}


PATHS = {
    "leave_request": "/mock/leave",
    "leave_cancel": "/mock/leave/cancel",
    "contacts_update": "/mock/employee/contacts",
}


async def execute_action(employee: str, action: str, details_json: str, idempotency_key: str) -> dict:
    if action not in PATHS:
        raise ActionError("unknown_action", f'действия "{action}" нет', available=list(ACTIONS))
    try:
        details = json.loads(details_json or "{}")
    except ValueError as e:
        raise ActionError("bad_details", "details_json не JSON") from e
    return await _call("POST", PATHS[action], {**details, "employee": employee, "idempotency_key": idempotency_key})


async def create_ticket(employee: str, subject: str, note: str) -> dict:
    return await _call("POST", "/mock/tickets", {"employee": employee, "subject": subject, "note": note})
