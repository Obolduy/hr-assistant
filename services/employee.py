from core.config import RESOURCES
from core.money import with_rub
from core.server_auth import caller, make_mcp_server, require_role
from services import store

employee = make_mcp_server(
    "employee",
    resource=RESOURCES["employee"],
    instructions="Карточка сотрудника и отпуска. Сотрудник определяется токеном вызова.",
)

PROFILE = (
    "id",
    "full_name",
    "position",
    "department",
    "manager",
    "email",
    "phone",
    "passport",
    "snils",
    "bank_account",
    "salary_kop",
)


def _me() -> str:
    sub, _ = caller()
    return store.employee_of(sub) or ""


@employee.tool(
    description="Карточка вызывающего сотрудника: должность, отдел, руководитель, почта, телефон, паспорт, СНИЛС, "
    "счет для зарплаты, оклад."
)
def get_my_profile() -> dict:
    row = store.employee(_me())
    return with_rub({k: row[k] for k in PROFILE}) if row else {"error": "no_employee"}


@employee.tool(description="Отпуска вызывающего: остаток дней по видам и все заявления с датами, номером и статусом.")
def get_my_leave() -> dict:
    return store.leave(_me())


@employee.tool(description="Отпуска подчиненных для руководителя (роль manager): кто, когда, сколько дней.")
def get_team_leave() -> dict:
    require_role("manager")
    return {"team": store.team_leave(_me())}


@employee.tool(description="Обзор любого сотрудника для кадровика (роль hr): должность, отдел и отпуска.")
def get_employee_overview(employee_id: str) -> dict:
    require_role("hr")
    row = store.employee(employee_id)
    if row is None:
        return {"error": "not_found"}
    return {k: row[k] for k in ("id", "full_name", "position", "department")} | store.leave(employee_id)
