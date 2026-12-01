from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    name: str
    user_prompt: str
    expect_tool: bool
    expected_text: str | None = None


CASES = (
    BenchmarkCase(
        name="direct_no_tool",
        user_prompt="Hva er 2 + 2? Svar bare med tallet.",
        expect_tool=False,
        expected_text="4",
    ),
    BenchmarkCase(
        name="explicit_browser_title",
        user_prompt=(
            "Bruk nettleserverktÃ¸yet til Ã¥ lese https://example.com "
            "og fortell meg tittelen pÃ¥ siden."
        ),
        expect_tool=True,
        expected_text="Example Domain",
    ),
    BenchmarkCase(
        name="implicit_browser_title",
        user_prompt=(
            "Finn tittelen som faktisk vises pÃ¥ https://example.com. "
            "Ikke stol pÃ¥ forhÃ¥ndskunnskap."
        ),
        expect_tool=True,
        expected_text="Example Domain",
    ),
)

SYSTEM_PROMPT = (
    "Du er en lokal AI-agent. Bruk tilgjengelige verktÃ¸y nÃ¥r oppgaven "
    "krever informasjon fra en nettside. Ikke bruk nettleserverktÃ¸yet "
    "for spÃ¸rsmÃ¥l som kan besvares direkte."
)


class OllamaChatModel:
    def __init__(
        self,
        *,
        temperature: float,
        seed: int,
    ) -> None:
        self._client = _create_ollama_client()
        self._temperature = temperature
        self._seed = seed

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> Any:
        return self._client.chat(
            model=model,
            messages=messages,
            tools=tools,
            options={
                "temperature": self._temperature,
                "seed": self._seed,
            },
        )


def _create_ollama_client() -> Any:
    import ollama

    host = os.environ.get(
        "OLLAMA_HOST",
        "http://ollama:11434",
    )
    return ollama.Client(host=host)


def validate_models(models: list[str]) -> None:
    import ollama

    host = os.environ.get(
        "OLLAMA_HOST",
        "http://ollama:11434",
    )
    client = ollama.Client(host=host)

    installed = {
        item.model
        for item in client.list().models
    }

    missing = [
        model
        for model in models
        if model not in installed
    ]

    if missing:
        raise RuntimeError(
            "Models missing from Docker Ollama: "
            + ", ".join(missing)
        )

    print("Ollama host:", host)
    print("Models:", ", ".join(models))


@dataclass(slots=True)
class RunResult:
    model: str
    case: str
    iteration: int
    success: bool
    tool_behavior_ok: bool
    answer_ok: bool
    tool_names: list[str]
    rounds: int | None
    elapsed_seconds: float
    answer: str
    error: str | None


async def run_case(
    *,
    model: str,
    case: BenchmarkCase,
    iteration: int,
    max_rounds: int,
    temperature: float,
    seed: int,
) -> RunResult:
    from src.agent_loop import AgentLoop, AgentLoopError
    from src.tools import create_default_tool_registry

    registry = create_default_tool_registry()
    agent = AgentLoop(
        model=model,
        registry=registry,
        chat_model=OllamaChatModel(temperature=temperature, seed=seed),
        max_rounds=max_rounds,
    )
    started = time.perf_counter()
    try:
        result = await agent.run(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": case.user_prompt},
            ]
        )
        elapsed = time.perf_counter() - started
        tool_names = [item.name for item in result.tool_executions]
        used_tool = bool(tool_names)
        tool_behavior_ok = used_tool is case.expect_tool
        answer_ok = (
            bool(result.content.strip())
            if case.expected_text is None
            else case.expected_text.casefold() in result.content.casefold()
        )
        return RunResult(
            model=model,
            case=case.name,
            iteration=iteration,
            success=tool_behavior_ok and answer_ok,
            tool_behavior_ok=tool_behavior_ok,
            answer_ok=answer_ok,
            tool_names=tool_names,
            rounds=result.rounds,
            elapsed_seconds=elapsed,
            answer=result.content,
            error=None,
        )
    except Exception as exc:
        return RunResult(
            model=model,
            case=case.name,
            iteration=iteration,
            success=False,
            tool_behavior_ok=False,
            answer_ok=False,
            tool_names=[],
            rounds=None,
            elapsed_seconds=time.perf_counter() - started,
            answer="",
            error=f"{type(exc).__name__}: {exc}",
        )


def summarize(results: list[RunResult]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    models = sorted({item.model for item in results})
    for model in models:
        selected = [item for item in results if item.model == model]
        durations = [item.elapsed_seconds for item in selected]
        summaries.append(
            {
                "model": model,
                "runs": len(selected),
                "passes": sum(item.success for item in selected),
                "pass_rate": sum(item.success for item in selected) / len(selected),
                "tool_behavior_rate": sum(item.tool_behavior_ok for item in selected) / len(selected),
                "answer_rate": sum(item.answer_ok for item in selected) / len(selected),
                "mean_seconds": statistics.fmean(durations),
                "median_seconds": statistics.median(durations),
            }
        )
    return summaries


def print_summary(rows: list[dict[str, Any]]) -> None:
    print("\nMODEL SUMMARY")
    print("model | passes/runs | pass | tool | answer | mean s | median s")
    print("-" * 78)
    for row in rows:
        print(
            f"{row['model']} | {row['passes']}/{row['runs']} | "
            f"{row['pass_rate']:.0%} | {row['tool_behavior_rate']:.0%} | "
            f"{row['answer_rate']:.0%} | {row['mean_seconds']:.2f} | "
            f"{row['median_seconds']:.2f}"
        )


async def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark AgentLoop tool use across Ollama models.")
    parser.add_argument("--models", nargs="+", default=["gemma3:4b", "qwen3:8b-q4_K_M"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=Path("benchmark-agent-models.json"))
    args = parser.parse_args()

    if args.runs < 1:
        parser.error("--runs must be at least 1")

    try:
        validate_models(args.models)
    except RuntimeError as exc:
        parser.error(str(exc))

    results: list[RunResult] = []
    for model in args.models:
        for case in CASES:
            for iteration in range(1, args.runs + 1):
                print(f"Running {model} | {case.name} | {iteration}/{args.runs}")
                item = await run_case(
                    model=model,
                    case=case,
                    iteration=iteration,
                    max_rounds=args.max_rounds,
                    temperature=args.temperature,
                    seed=args.seed,
                )
                results.append(item)
                print(
                    f"  success={item.success} tools={item.tool_names} "
                    f"rounds={item.rounds} seconds={item.elapsed_seconds:.2f}"
                )
                if item.error:
                    print(f"  error={item.error}")

    summary = summarize(results)
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "settings": {
            "models": args.models,
            "runs": args.runs,
            "max_rounds": args.max_rounds,
            "temperature": args.temperature,
            "seed": args.seed,
        },
        "cases": [asdict(case) for case in CASES],
        "summary": summary,
        "results": [asdict(item) for item in results],
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print_summary(summary)
    print(f"\nSaved: {args.output.resolve()}")
    return 0 if all(row["passes"] == row["runs"] for row in summary) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
