from dataclasses import dataclass

from pydantic import BaseModel

from inference.providers import Provider


class GuidedError(Exception):
    pass


@dataclass
class Answer:
    value: BaseModel
    provider: Provider
    input_tokens: int
    output_tokens: int


async def ask(messages: list[dict], schema: type[BaseModel], *, trace_id: str = "", tries: int = 2) -> Answer:
    raise NotImplementedError("домашка 2: ответ по JSON-схеме с повтором после ошибки")
