import json
import os
import time

from agents import Agent, AgentOutputSchema, ModelSettings

import inference
from core import db


def build_agent(name: str, instructions: str, tools: list | None = None, output_type=None) -> Agent:
    return Agent(
        name=name,
        instructions=instructions,
        tools=list(tools or []),
        model_settings=ModelSettings(temperature=float(os.environ.get("LLM_TEMPERATURE", "0"))),
        output_type=AgentOutputSchema(output_type, strict_json_schema=False) if output_type else None,
    )


def _field(raw, key):
    return raw.get(key) if isinstance(raw, dict) else getattr(raw, key, None)


def _loads(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value) if value.strip() else {}
    except ValueError:
        return value


def record(agent: Agent, result, provider, started: float, trace_id: str) -> None:
    usage = result.context_wrapper.usage
    peak = max((e.input_tokens + e.output_tokens for e in usage.request_usage_entries), default=0)
    write_call(agent.name, provider, usage.input_tokens or 0, usage.output_tokens or 0, peak, started, trace_id)


def write_call(name: str, provider, tokens_in: int, tokens_out: int, peak: int, started: float, trace_id: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "insert into llm_calls(trace_id, agent, model, provider, input_tokens, output_tokens, peak_tokens,"
            " latency_ms) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                trace_id or None,
                name,
                provider.model,
                provider.name,
                tokens_in,
                tokens_out,
                peak,
                int((time.perf_counter() - started) * 1000),
            ),
        )


async def call(agent: Agent, run_input, trace_id: str = ""):
    started = time.perf_counter()
    result, provider = await inference.run(agent, run_input, trace_id=trace_id, agent_id=agent.name)
    record(agent, result, provider, started, trace_id)
    return result


async def run_agent(agent: Agent, task: str, trace_id: str = "") -> dict:
    started = time.perf_counter()
    result = await call(agent, task, trace_id)
    outputs = {
        _field(item.raw_item, "call_id"): _loads(item.output)
        for item in result.new_items
        if item.type == "tool_call_output_item"
    }
    tools = [
        {
            "tool": item.tool_name or _field(item.raw_item, "name"),
            "args": _loads(_field(item.raw_item, "arguments")) or {},
            "result": outputs.get(_field(item.raw_item, "call_id")),
        }
        for item in result.new_items
        if item.type == "tool_call_item"
    ]
    report = result.final_output
    if not isinstance(report, str):
        report = json.dumps(report, ensure_ascii=False, default=str)
    return {"report": report, "tools": tools, "seconds": round(time.perf_counter() - started, 2)}
