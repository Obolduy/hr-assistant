from core.config import RESOURCES
from core.money import with_rub
from core.server_auth import caller, make_mcp_server
from services import store

payroll = make_mcp_server(
    "payroll",
    resource=RESOURCES["payroll"],
    instructions="Расчетные листки. Сотрудник определяется токеном вызова.",
)


@payroll.tool(
    description="Расчетные листки вызывающего: строки начислений и удержаний, сумма к выплате. period в формате "
    "ГГГГ-ММ, без него вернутся все месяцы."
)
def list_my_payslips(period: str | None = None) -> dict:
    sub, _ = caller()
    return with_rub(store.payslip(store.employee_of(sub) or "", period))
