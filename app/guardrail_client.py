from dataclasses import dataclass

import httpx

from core import config


@dataclass
class Verdict:
    safe: bool
    category: str = ""
    available: bool = True


async def check(text: str, mode: str) -> Verdict:
    try:
        async with httpx.AsyncClient(base_url=config.GUARDRAIL_URL, trust_env=False, timeout=5) as client:
            r = await client.post("/check", json={"text": text, "mode": mode})
        r.raise_for_status()
    except httpx.HTTPError:
        return Verdict(safe=True, available=False)
    body = r.json()
    return Verdict(safe=body.get("verdict") == "safe", category=body.get("category", ""))
