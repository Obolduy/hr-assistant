import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

import inference
from app import cards, orchestrator, permissions, sessions


@asynccontextmanager
async def lifespan(app: FastAPI):
    inference.setup_pool()
    yield


app = FastAPI(title="hr-assistant", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def model_info() -> dict:
    first = inference.PROVIDERS[0]
    return {
        "provider": first.name,
        "model": first.model,
        "reasoning": first.reasoning,
        "temperature": os.environ.get("LLM_TEMPERATURE", "0"),
    }


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "service": "backend", "model": model_info()}


@app.post("/api/session")
async def create_session(body: dict) -> dict:
    try:
        session = await sessions.open_session(body.get("user", ""))
    except KeyError as e:
        raise HTTPException(status_code=400, detail="неизвестный пользователь") from e
    return {
        "session_id": session.session_id,
        "name": session.user["name"],
        "role": session.user["role"],
        "visible_tools": permissions.visible_tools(session.allowlist, session.pool.tool_names()),
    }


@app.post("/api/cards/{pending_id}/decision")
async def decide(pending_id: str, body: dict) -> dict:
    session = sessions.get(body.get("session_id", ""))
    if session is None:
        raise HTTPException(status_code=404, detail="сессия не найдена")
    card = cards.find(session, pending_id)
    if card is None:
        return {"outcome": "no_card", "text": "Карточка не найдена или истекла."}
    session.trace_id = f"tr_{uuid.uuid4().hex[:12]}"
    if body.get("answer") == "yes":
        return {"outcome": "answered", "text": await orchestrator.execute_card(session, card)}
    if body.get("answer") == "no":
        return {"outcome": "answered", "text": await orchestrator.answer_card(session, card, "no")}
    raise HTTPException(status_code=400, detail="answer: yes или no")


@app.post("/api/chat")
async def chat(body: dict) -> StreamingResponse:
    session = sessions.get(body.get("session_id", ""))
    if session is None:
        raise HTTPException(status_code=404, detail="сессия не найдена")
    message = str(body.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=400, detail="пустое сообщение")

    queue: asyncio.Queue = asyncio.Queue()

    async def run() -> None:
        try:
            await orchestrator.run_turn(session, message, queue.put)
        except Exception as e:
            await queue.put({"type": "error", "detail": str(e)[:200]})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())

    async def stream():
        try:
            while (event := await queue.get()) is not None:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield 'data: {"type": "done"}\n\n'
        finally:
            task.cancel()

    return StreamingResponse(stream(), media_type="text/event-stream")
