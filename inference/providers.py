import os
import time
from collections import OrderedDict
from dataclasses import dataclass, replace

import httpx
from agents import Agent, Model, ModelSettings, OpenAIChatCompletionsModel, Runner, set_tracing_disabled
from openai import APIConnectionError, AsyncOpenAI, InternalServerError, RateLimitError

RETRYABLE = (RateLimitError, InternalServerError, APIConnectionError)
TIMEOUT_SEC = 180
MAX_TURNS = 6
MAX_TRACES = 1000


@dataclass
class Provider:
    name: str
    model: str
    client: AsyncOpenAI
    reasoning: str = ""
    cooldown_until: float = 0.0

    def settings(self) -> ModelSettings:
        return ModelSettings(extra_args={"reasoning_effort": self.reasoning} if self.reasoning else None)

    def live(self) -> bool:
        return time.monotonic() >= self.cooldown_until

    def cool_down(self) -> None:
        self.cooldown_until = time.monotonic() + float(os.environ.get("LLM_FAILOVER_COOLDOWN_SEC", "60"))


PROVIDERS: list[Provider] = []
TRACES: OrderedDict[str, str] = OrderedDict()


def _from_env(name: str) -> Provider | None:
    prefix = f"LLM_{name.upper()}_"
    base_url, model = os.environ.get(prefix + "BASE_URL", ""), os.environ.get(prefix + "MODEL", "")
    if not base_url or not model:
        return None
    client = AsyncOpenAI(
        base_url=base_url,
        api_key=os.environ.get(prefix + "API_KEY") or "none",
        max_retries=0,
        http_client=httpx.AsyncClient(trust_env=False, timeout=TIMEOUT_SEC),
    )
    return Provider(name, model, client, os.environ.get(prefix + "REASONING", ""))


def setup_pool() -> list[Provider]:
    set_tracing_disabled(True)
    names = [n.strip() for n in os.environ.get("LLM_PROVIDER_ORDER", "cloud,local").split(",") if n.strip()]
    PROVIDERS[:] = [p for p in map(_from_env, names) if p is not None]
    TRACES.clear()
    if not PROVIDERS:
        raise SystemExit("Пул пуст: заполните LLM_LOCAL_* или LLM_CLOUD_* в .env")
    return PROVIDERS


def enabled() -> bool:
    return bool(PROVIDERS)


def _stick(trace_id: str, provider: Provider) -> None:
    if not trace_id:
        return
    TRACES[trace_id] = provider.name
    TRACES.move_to_end(trace_id)
    if len(TRACES) > MAX_TRACES:
        TRACES.popitem(last=False)


def candidates(trace_id: str = "") -> list[Provider]:
    live = [p for p in PROVIDERS if p.live()] or PROVIDERS[:1]
    return sorted(live, key=lambda p: p.name != TRACES.get(trace_id))


def resolve(trace_id: str, agent_id: str = "") -> Provider:
    provider = candidates(trace_id)[0]
    _stick(trace_id, provider)
    return provider


class PoolModel(Model):
    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id
        self.used: Provider | None = None

    async def get_response(self, system_instructions, input, model_settings, *args, **kwargs):
        last_error: Exception | None = None
        for provider in candidates(self.trace_id):
            model = OpenAIChatCompletionsModel(model=provider.model, openai_client=provider.client)
            try:
                settings = model_settings.resolve(provider.settings())
                response = await model.get_response(system_instructions, input, settings, *args, **kwargs)
            except RETRYABLE as error:
                provider.cool_down()
                last_error = error
                continue
            self.used = provider
            _stick(self.trace_id, provider)
            return response
        raise last_error or RuntimeError("пул провайдеров пуст")

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError("потоковый ответ в контуре не используется")


async def run(agent: Agent, run_input, *, trace_id: str = "", agent_id: str = "") -> tuple[object, Provider]:
    model = PoolModel(trace_id)
    result = await Runner.run(replace(agent, model=model), run_input, max_turns=MAX_TURNS)
    return result, model.used
