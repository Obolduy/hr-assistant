import uuid
from dataclasses import dataclass, field

from app import permissions
from core.mcpclient import McpPool
from core.tokens import Tokens
from services import store


@dataclass
class Session:
    login: str
    user: dict
    tokens: Tokens
    pool: McpPool
    claims: dict
    thread: list = field(default_factory=list)
    planner: object | None = None
    trace_id: str = ""
    clarifications: int = 0
    last_confirmed: tuple | None = None
    allowlist: permissions.Allowlist | None = None
    pep: object | None = None
    guard: dict = field(default_factory=lambda: {"ok": True})
    session_id: str = field(default_factory=lambda: f"sess_{uuid.uuid4().hex[:8]}")

    @property
    def employee_id(self) -> str:
        return self.user["employee_id"] or ""


SESSIONS: dict[str, Session] = {}


async def open_session(login: str) -> Session:
    user = store.user(login)
    if user is None:
        raise KeyError(login)
    tokens = Tokens(login)
    claims = await tokens.claims("employee")
    pool = McpPool(tokens, resource_keys=("employee", "payroll", "kb", "actions"))
    await pool.connect()
    session = Session(
        login=login,
        user=user,
        tokens=tokens,
        pool=pool,
        claims=claims,
        allowlist=permissions.allowlist_from_claims(claims),
    )
    SESSIONS[session.session_id] = session
    return session


def pep_of(session: Session):
    from app.pep import Pep

    if session.pep is None:
        session.pep = Pep(session.session_id, session.claims, session.guard)
    return session.pep


def get(session_id: str) -> Session | None:
    return SESSIONS.get(session_id)
