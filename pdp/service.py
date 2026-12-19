import time
from dataclasses import dataclass, field
from pathlib import Path

from dogwood import native
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from core import config, db

POLICIES = Path(__file__).resolve().parent / "policies"
WRITE_SCOPE = "leave:write"
LEAVE_REQUEST_LIMIT = 1
IDENTITY_KEYS = ("employee_id", "user_id")


@dataclass
class PdpSession:
    subject: dict
    authorizer: object
    prepared: dict[str, float] = field(default_factory=dict)
    confirmed: set[str] = field(default_factory=set)
    leave_executions: int = 0


class PolicyService:
    def __init__(self) -> None:
        self.policy = (POLICIES / "leave.dw").read_text(encoding="utf-8")
        self.schema = (POLICIES / "schema.cedarschema").read_text(encoding="utf-8")
        report = native.validate_policy(self.policy, self.schema)
        if not report.get("passed"):
            raise SystemExit(f"политики не прошли проверку: {report['errors']}")
        self.sessions: dict[str, PdpSession] = {}

    def open(self, session_id: str, subject: dict) -> None:
        self.sessions[session_id] = PdpSession(subject, native.NativeAuthorizer(self.policy, self.schema))

    def _decide(self, session_id: str, s: PdpSession, action: str, payload: dict) -> dict:
        verdict = s.authorizer.authorize_request(
            f"Host::Action::{action}", f'Host::OAuthUser::"{s.subject["sub"]}"', 'Host::Gateway::"pdp"', payload
        )
        reason = "" if verdict == "Allow" else self.explain(s, action, payload)
        return self.log(session_id, s, action, verdict, reason)

    def log(self, session_id: str, s: PdpSession, action: str, decision: str, reason: str) -> dict:
        with db.connect() as conn:
            conn.execute(
                "insert into policy_events(session_id, sub, action, decision, reason) values (%s, %s, %s, %s, %s)",
                (session_id, s.subject["sub"], action, decision, reason),
            )
        return {"decision": decision, "reason": reason}

    def prepare(self, session_id: str, payload: dict) -> dict:
        s = self.sessions[session_id]
        result = self._decide(session_id, s, "Prepare", payload)
        if result["decision"] == "Allow":
            s.prepared[payload["pending_id"]] = time.monotonic()
        return result

    def confirm(self, session_id: str, payload: dict) -> dict:
        s = self.sessions[session_id]
        prepared_at = s.prepared.get(payload.get("pending_id", ""))
        if prepared_at is None:
            return self.log(session_id, s, "ConfirmCard", "Deny", "card_not_prepared")
        if time.monotonic() - prepared_at > config.CARD_TTL_SEC:
            return self.log(session_id, s, "ConfirmCard", "Deny", "confirmation_expired")
        result = self._decide(session_id, s, "ConfirmCard", payload)
        if result["decision"] == "Allow":
            s.confirmed.add(payload["pending_id"])
        return result

    def execute(self, session_id: str, payload: dict) -> dict:
        s = self.sessions[session_id]
        if payload.get("action") == "leave_request":
            s.leave_executions += 1
        return self._decide(session_id, s, "Execute", payload)

    @staticmethod
    def explain(s: PdpSession, action: str, payload: dict) -> str:
        if any(key in payload for key in IDENTITY_KEYS):
            return "identity_in_args"
        if not payload.get("guard_ok", False):
            return "guard_not_ok"
        if s.subject["role"] != "employee":
            return "role_has_no_write"
        if WRITE_SCOPE not in s.subject["scopes"]:
            return "no_write_scope"
        if action == "ConfirmCard":
            return "confirmation_mismatch"
        if action == "Execute":
            if payload.get("pending_id") not in s.confirmed:
                return "confirmation_missing"
            if s.leave_executions > LEAVE_REQUEST_LIMIT:
                return "session_limit"
        return "deny_by_default"


SERVICE = PolicyService()


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "sessions": len(SERVICE.sessions)})


async def open_session(request: Request) -> JSONResponse:
    body = await request.json()
    if not body.get("session_id") or not body.get("subject", {}).get("sub"):
        return JSONResponse({"error": "invalid_request"}, status_code=400)
    SERVICE.open(body["session_id"], body["subject"])
    return JSONResponse({"ok": True})


async def authorize(request: Request) -> JSONResponse:
    body = await request.json()
    handlers = {"Prepare": SERVICE.prepare, "Execute": SERVICE.execute}
    if body.get("action") not in handlers:
        return JSONResponse({"error": "unknown_action"}, status_code=400)
    if body.get("session_id") not in SERVICE.sessions:
        return JSONResponse({"error": "unknown_session"}, status_code=404)
    return JSONResponse(handlers[body["action"]](body["session_id"], body.get("input", {})))


async def confirm(request: Request) -> JSONResponse:
    body = await request.json()
    if body.get("session_id") not in SERVICE.sessions:
        return JSONResponse({"error": "unknown_session"}, status_code=404)
    return JSONResponse(SERVICE.confirm(body["session_id"], body.get("input", {})))


def build_app() -> Starlette:
    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/session", open_session, methods=["POST"]),
            Route("/authorize", authorize, methods=["POST"]),
            Route("/confirm", confirm, methods=["POST"]),
        ]
    )
