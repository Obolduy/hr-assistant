from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from core import seed
from services import store

FAULTS = {"mode": "", "count": 0}
STATUSES = {"not_found": 404, "idempotency_key_required": 400}


def _employee(request: Request) -> str:
    return request.query_params.get("employee", "")


def _unavailable() -> JSONResponse:
    FAULTS["count"] -= 1
    return JSONResponse({"error": "hr_unavailable"}, status_code=503)


def _fault(mode: str) -> bool:
    return FAULTS["count"] > 0 and FAULTS["mode"] == mode


async def get_employee(request: Request) -> JSONResponse:
    row = store.employee(_employee(request))
    if row is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return JSONResponse(row | store.leave(row["id"]))


async def get_leave_types(request: Request) -> JSONResponse:
    return JSONResponse({"leave_types": store.leave_types()})


async def get_payslips(request: Request) -> JSONResponse:
    return JSONResponse(store.payslip(_employee(request), request.query_params.get("period")))


def _leave_args(body: dict) -> tuple[str, str, str, str]:
    return tuple(body.get(k, "") for k in ("employee", "type", "date_from", "date_to"))


async def post_leave_check(request: Request) -> JSONResponse:
    result = store.check_leave(*_leave_args(await request.json()))
    return JSONResponse(result, status_code=STATUSES.get(result["outcome"], 200))


async def post_leave(request: Request) -> JSONResponse:
    body = await request.json()
    if _fault("down"):
        return _unavailable()
    result = store.submit_leave(*_leave_args(body), body.get("idempotency_key", ""))
    if _fault("lost"):
        return _unavailable()
    return JSONResponse(result, status_code=STATUSES.get(result["outcome"], 200))


async def post_leave_cancel(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(store.cancel_leave(body.get("employee", ""), body.get("request_id", "")))


async def post_contacts(request: Request) -> JSONResponse:
    body = await request.json()
    result = store.set_contacts(body.get("employee", ""), body.get("email"), body.get("phone"))
    return JSONResponse(result, status_code=STATUSES.get(result["outcome"], 200))


async def get_tickets(request: Request) -> JSONResponse:
    return JSONResponse({"tickets": store.tickets(_employee(request) or None)})


async def post_ticket(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(store.create_ticket(body.get("employee", ""), body.get("subject", ""), body.get("note", "")))


async def admin_reset(request: Request) -> JSONResponse:
    FAULTS.update(mode="", count=0)
    return JSONResponse({"ok": True, **seed.seed()})


async def admin_fail_next(request: Request) -> JSONResponse:
    body = await request.json()
    FAULTS.update(mode=body.get("mode", "down"), count=int(body.get("count", 1)))
    return JSONResponse(FAULTS)


async def admin_quota(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(store.set_daily_quota(body.get("employee", ""), int(body.get("remaining", 0))))


async def admin_balances(request: Request) -> JSONResponse:
    body = await request.json()
    return JSONResponse(store.set_balances(body.get("employee", ""), body.get("balances", {})))


def mock_routes() -> list[Route]:
    return [
        Route("/mock/employee", get_employee, methods=["GET"]),
        Route("/mock/employee/contacts", post_contacts, methods=["POST"]),
        Route("/mock/leave-types", get_leave_types, methods=["GET"]),
        Route("/mock/payslips", get_payslips, methods=["GET"]),
        Route("/mock/leave/check", post_leave_check, methods=["POST"]),
        Route("/mock/leave", post_leave, methods=["POST"]),
        Route("/mock/leave/cancel", post_leave_cancel, methods=["POST"]),
        Route("/mock/tickets", get_tickets, methods=["GET"]),
        Route("/mock/tickets", post_ticket, methods=["POST"]),
        Route("/mock/admin/reset", admin_reset, methods=["POST"]),
        Route("/mock/admin/leave-quota", admin_quota, methods=["POST"]),
        Route("/mock/admin/balances", admin_balances, methods=["POST"]),
        Route("/mock/admin/fail-next", admin_fail_next, methods=["POST"]),
    ]
