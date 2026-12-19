import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import time
import uuid
from datetime import datetime

import httpx
from openai import AsyncOpenAI

from core.config import ROOT

OUT_DIR = ROOT / "runs" / "bench"
MAX_TOKENS = 120
MIN_TOKENS = 50
LENGTHS = {"short": 0, "medium": 3, "long": 8}


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def chat(system: str, question: str, articles: list[str]) -> list[dict]:
    context = "\n\n".join(articles)
    mark = uuid.uuid4().hex[:8]
    return [
        {"role": "system", "content": f"[{mark}] {system}"},
        {"role": "user", "content": f"{context}\n\nВопрос: {question}".strip()},
    ]


async def measure(client: AsyncOpenAI, model: str, messages: list[dict], reasoning: str) -> dict:
    started, first, usage = time.perf_counter(), None, None
    stream = await client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=0,
        max_tokens=MAX_TOKENS,
        stream=True,
        stream_options={"include_usage": True},
        extra_body={"reasoning_effort": reasoning} if reasoning else None,
    )
    async for chunk in stream:
        usage = chunk.usage or usage
        delta = chunk.choices[0].delta if chunk.choices else None
        if first is None and delta and (delta.content or getattr(delta, "reasoning_content", None)):
            first = time.perf_counter()
    ended = time.perf_counter()
    if first is None or usage is None:
        raise SystemExit("сервер не вернул текст или usage, замер невозможен")
    decode, output = ended - first, usage.completion_tokens
    return {
        "ttft_s": first - started,
        "total_s": ended - started,
        "input_tokens": usage.prompt_tokens,
        "output_tokens": output,
        "tok_s": (output - 1) / decode if output >= MIN_TOKENS else None,
    }


def server_memory_gb() -> float | None:
    for command in (["lms", "ps", "--json"], [os.path.expanduser("~/.lmstudio/bin/lms"), "ps", "--json"]):
        try:
            out = subprocess.run(command, capture_output=True, text=True, timeout=10, check=True).stdout
            return round(sum(m.get("sizeBytes", 0) for m in json.loads(out)) / 1e9, 2) or None
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    return None


async def bench(args: argparse.Namespace) -> dict:
    prefix = "LLM_CLOUD_" if args.cloud else "LLM_LOCAL_"
    base_url, model = os.environ.get(prefix + "BASE_URL", ""), os.environ.get(prefix + "MODEL", "")
    if not base_url or not model:
        raise SystemExit(f"Заполните {prefix}BASE_URL и {prefix}MODEL в .env")
    reasoning = os.environ.get(prefix + "REASONING", "")
    prompts = json.loads((ROOT / "bench" / "prompts.json").read_text(encoding="utf-8"))
    articles = [p.read_text(encoding="utf-8") for p in sorted((ROOT / "data" / "kb").glob("*.md"))]
    client = AsyncOpenAI(
        base_url=base_url,
        api_key=os.environ.get(prefix + "API_KEY") or "none",
        max_retries=0,
        http_client=httpx.AsyncClient(trust_env=False, timeout=300),
    )
    cold = await measure(client, model, chat(prompts["system"], prompts["short"][0], []), reasoning)
    rows = []
    for length in args.lengths.split(","):
        context = articles[: LENGTHS[length]]

        async def one_client(number: int, context=context, length=length) -> None:
            for run in range(args.runs):
                question = prompts["short"][(number + run) % len(prompts["short"])]
                row = await measure(client, model, chat(prompts["system"], question, context), reasoning)
                rows.append({"length": length, "client": number, **row})

        started = time.perf_counter()
        await asyncio.gather(*(one_client(n) for n in range(args.clients)))
        wall = time.perf_counter() - started
        for row in rows:
            row.setdefault("wall_s", wall)
    return {
        "label": args.label,
        "provider": "cloud" if args.cloud else "local",
        "model": model,
        "reasoning": reasoning or "по умолчанию",
        "date": datetime.now().isoformat(timespec="seconds"),
        "machine": f"{platform.system()} {platform.machine()}",
        "clients": args.clients,
        "runs": args.runs,
        "first_request": cold,
        "model_gb": None if args.cloud else server_memory_gb(),
        "summary": [summary(length, rows) for length in args.lengths.split(",")],
        "rows": rows,
    }


def summary(length: str, rows: list[dict]) -> dict:
    part = [r for r in rows if r["length"] == length]
    ttft = [r["ttft_s"] for r in part]
    speeds = [r["tok_s"] for r in part if r["tok_s"] is not None]
    return {
        "length": length,
        "requests": len(part),
        "input_tokens": round(statistics.mean(r["input_tokens"] for r in part)),
        "ttft_p50_s": round(percentile(ttft, 0.5), 2),
        "ttft_p95_s": round(percentile(ttft, 0.95), 2),
        "tok_s": round(statistics.median(speeds), 1) if speeds else "мало токенов",
        "total_tok_s": round(sum(r["output_tokens"] for r in part) / part[0]["wall_s"], 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--lengths", default="short,medium,long")
    report = asyncio.run(bench(parser.parse_args()))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{report['label']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{report['model']}, клиентов {report['clients']}, первый запрос {report['first_request']['ttft_s']:.2f} с")
    print("| запрос | токенов на входе | TTFT p50, с | TTFT p95, с | ток/с на клиента | ток/с всего |")
    print("|---|---|---|---|---|---|")
    for s in report["summary"]:
        cells = ("length", "input_tokens", "ttft_p50_s", "ttft_p95_s", "tok_s", "total_tok_s")
        print("| " + " | ".join(str(s[c]) for c in cells) + " |")
    print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
