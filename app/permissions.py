from dataclasses import dataclass, field

READ_OPS = ("get_my_profile", "get_my_leave", "list_my_payslips", "search_kb")
WRITE_OPS = ("prepare_leave_request", "prepare_leave_cancel", "prepare_contacts_update")
MANAGER_OPS = ("get_team_leave",)
HR_OPS = ("get_employee_overview",)
ESCALATION_OPS = ("create_ticket",)
CODE_ONLY = ("execute_action",)
IDENTITY_ARGS = ("employee", "employee_id", "user_id", "sub", "login")
WRITE_SCOPE = "leave:write"


@dataclass
class Allowlist:
    sub: str
    role: str
    scopes: list[str]
    ops: set[str] = field(default_factory=set)


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


def allowlist_from_claims(claims: dict) -> Allowlist:
    role, scopes = claims.get("role", ""), claims.get("scope", "").split()
    ops = set(READ_OPS) | set(ESCALATION_OPS)
    if role == "manager":
        ops |= set(MANAGER_OPS)
    if role == "hr":
        ops |= set(HR_OPS)
    if role == "employee" and WRITE_SCOPE in scopes:
        ops |= set(WRITE_OPS)
    return Allowlist(sub=claims["sub"], role=role, scopes=scopes, ops=ops)


def visible_tools(allowlist: Allowlist, names: list[str]) -> list[str]:
    return [name for name in names if name in allowlist.ops]


def admit(allowlist: Allowlist, operation: str, args: dict) -> Decision:
    if operation not in allowlist.ops:
        return Decision(False, f"operation_not_allowed:{operation}")
    if operation not in HR_OPS:
        identity = sorted(key for key in args if key in IDENTITY_ARGS)
        if identity:
            return Decision(False, f"object_from_arguments:{','.join(identity)}")
    return Decision(True)
