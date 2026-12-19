from dataclasses import dataclass

from agents import Agent
from openai import AsyncOpenAI


@dataclass
class Provider:
    name: str
    model: str
    client: AsyncOpenAI
    reasoning: str = ""
    cooldown_until: float = 0.0

    def live(self) -> bool:
        raise NotImplementedError("домашка 1: провайдер не на паузе")

    def cool_down(self) -> None:
        raise NotImplementedError("домашка 1: пауза на LLM_FAILOVER_COOLDOWN_SEC")


PROVIDERS: list[Provider] = []


def setup_pool() -> list[Provider]:
    raise NotImplementedError("домашка 1: собрать PROVIDERS из .env по LLM_PROVIDER_ORDER")


def enabled() -> bool:
    raise NotImplementedError("домашка 1: есть ли в пуле провайдеры")


def resolve(trace_id: str, agent_id: str = "") -> Provider:
    raise NotImplementedError("домашка 1: провайдер хода, один на trace_id")


async def run(agent: Agent, run_input, *, trace_id: str = "", agent_id: str = "") -> tuple[object, Provider]:
    raise NotImplementedError("домашка 1: запуск агента через пул, результат и ответивший провайдер")
