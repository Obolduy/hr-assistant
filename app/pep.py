import json
from dataclasses import dataclass

import httpx

from core import config


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


class Pep:
    def __init__(self, session_id: str, claims: dict, guard: dict) -> None:
        self.session_id = session_id
        self.guard = guard
        self.subject = {"sub": claims["sub"], "role": claims.get("role", ""), "scopes": claims.get("scope", "").split()}
        self.opened = False

    async def _post(self, path: str, body: dict) -> dict:
        async with httpx.AsyncClient(base_url=config.PDP_URL, trust_env=False, timeout=5) as client:
            r = await client.post(path, json=body)
        r.raise_for_status()
        return r.json()

    async def _ask(self, path: str, action: str, card) -> Decision:
        payload = {
            "session_id": self.session_id,
            "action": action,
            "input": {
                "action": card.action,
                "pending_id": card.pending_id,
                "details": json.dumps(card.details, ensure_ascii=False),
                "guard_ok": bool(self.guard.get("ok")),
                **self.subject,
            },
        }
        for attempt in range(2):
            try:
                if not self.opened:
                    await self._post("/session", {"session_id": self.session_id, "subject": self.subject})
                    self.opened = True
                body = await self._post(path, payload)
                break
            except httpx.HTTPStatusError as e:
                if e.response.status_code != 404 or attempt:
                    return Decision(False, "pdp_unavailable")
                self.opened = False
            except httpx.HTTPError:
                return Decision(False, "pdp_unavailable")
        return Decision(body.get("decision") == "Allow", body.get("reason", ""))

    async def prepare(self, card) -> Decision:
        return await self._ask("/authorize", "Prepare", card)

    async def confirm(self, card) -> Decision:
        return await self._ask("/confirm", "ConfirmCard", card)

    async def execute(self, card) -> Decision:
        return await self._ask("/authorize", "Execute", card)
