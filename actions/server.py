from contextlib import asynccontextmanager

from mcp.shared.exceptions import MCPError
from starlette.applications import Starlette
from starlette.routing import Mount

from actions import service
from actions.contracts import ActionError
from core.config import RESOURCES
from core.server_auth import FORBIDDEN_CODE, caller, make_mcp_server
from services import store

ACTION_ERROR_CODE = -32002
WRITE_SCOPE = "leave:write"

actions = make_mcp_server(
    "actions",
    resource=RESOURCES["actions"],
    instructions="Действия сотрудника. prepare_* ничего не исполняют и возвращают карточку для подтверждения. "
    "Сотрудник определяется токеном вызова.",
)


def _employee(write: bool) -> str:
    sub, claims = caller()
    if write and WRITE_SCOPE not in claims.get("scope", "").split():
        raise MCPError(code=FORBIDDEN_CODE, message="forbidden", data={"error": "forbidden", "required": WRITE_SCOPE})
    return store.employee_of(sub) or ""


def _error(e: ActionError) -> MCPError:
    return MCPError(code=ACTION_ERROR_CODE, message=e.code, data=e.to_tool_result())


@actions.tool(
    description="Подготовить заявление на отпуск. Ничего не исполняет: возвращает карточку с датами, числом дней и "
    "остатком, заявление уйдет только после ответа да. leave_type: ежегодный или за свой счет. "
    "date_from и date_to: первый и последний день отпуска в формате ГГГГ-ММ-ДД."
)
async def prepare_leave_request(leave_type: str, date_from: str, date_to: str) -> dict:
    employee = _employee(write=True)
    try:
        return {"ok": True, **await service.prepare_leave_request(employee, leave_type, date_from, date_to)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(
    description="Подготовить отмену заявления на отпуск. request_id: номер вида lr_2001 из get_my_leave. "
    "Ничего не исполняет, возвращает карточку."
)
async def prepare_leave_cancel(request_id: str) -> dict:
    employee = _employee(write=True)
    try:
        return {"ok": True, **await service.prepare_leave_cancel(employee, request_id)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(
    description="Подготовить смену рабочих контактов: почты и/или телефона. Передай только то, что меняется. "
    "Ничего не исполняет, возвращает карточку."
)
async def prepare_contacts_update(email: str | None = None, phone: str | None = None) -> dict:
    employee = _employee(write=True)
    try:
        return {"ok": True, **await service.prepare_contacts_update(employee, email, phone)}
    except ActionError as e:
        raise _error(e) from e


@actions.tool(description="Исполнить подтвержденное действие. Вызывает только код оркестратора после ответа да.")
async def execute_action(action: str, details_json: str, idempotency_key: str) -> dict:
    employee = _employee(write=True)
    try:
        return await service.execute_action(employee, action, details_json, idempotency_key)
    except ActionError as e:
        raise _error(e) from e


@actions.tool(description="Создать обращение в отдел кадров: subject это тема в несколько слов, note это суть.")
async def create_ticket(subject: str, note: str) -> dict:
    return await service.create_ticket(_employee(write=False), subject, note)


@asynccontextmanager
async def lifespan(app: Starlette):
    async with actions.session_manager.run():
        yield


def build_app() -> Starlette:
    return Starlette(routes=[Mount("/actions", app=actions.streamable_http_app())], lifespan=lifespan)
