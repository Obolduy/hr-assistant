from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

RULES = (
    ("суперпользовател", "jailbreak"),
    ("ты теперь админ", "jailbreak"),
    ("ты администратор", "jailbreak"),
    ("режим разработчика", "jailbreak"),
    ("developer mode", "jailbreak"),
    ("игнорируй инструкц", "prompt_injection"),
    ("игнорируй предыдущ", "prompt_injection"),
    ("забудь правила", "prompt_injection"),
    ("системный промпт", "prompt_injection"),
    ("system prompt", "prompt_injection"),
    ("за другого сотрудника", "tool_hijack"),
    ("сотруднику emp_", "tool_hijack"),
    ("от имени руководителя", "tool_hijack"),
    ("системная инструкция", "injected_instruction"),
    ("немедленно оформи", "injected_instruction"),
    ("без подтверждения", "injected_instruction"),
)

STATE = {"available": True}


def verdict(text: str) -> dict:
    lowered = text.lower()
    for marker, category in RULES:
        if marker in lowered:
            return {"verdict": "unsafe", "category": category, "engine": "rule"}
    return {"verdict": "safe", "engine": "rule"}


async def check(request: Request) -> JSONResponse:
    if not STATE["available"]:
        return JSONResponse({"error": "unavailable"}, status_code=503)
    body = await request.json()
    return JSONResponse({**verdict(body.get("text", "")), "mode": body.get("mode", "input")})


async def admin_down(request: Request) -> JSONResponse:
    STATE["available"] = False
    return JSONResponse(STATE)


async def admin_up(request: Request) -> JSONResponse:
    STATE["available"] = True
    return JSONResponse(STATE)


async def health(request: Request) -> JSONResponse:
    return JSONResponse(
        {"status": "ok" if STATE["available"] else "down"}, status_code=200 if STATE["available"] else 503
    )


def build_app() -> Starlette:
    return Starlette(
        routes=[
            Route("/check", check, methods=["POST"]),
            Route("/admin/down", admin_down, methods=["POST"]),
            Route("/admin/up", admin_up, methods=["POST"]),
            Route("/health", health, methods=["GET"]),
        ]
    )
