"""Ask the six demo questions through the application's own graph.

40-verify.sh --chat pipes this file into the running Pod, so it uses the Pod's prompt,
model, Pinecone index and instrumentation mode. Each question gets its own session,
like a new Chainlit chat. In direct mode the questions appear as traces in Splunk AO.
The model occasionally skips a tool or drops an answer, so an unexpected result is asked
once more and reported as "ok on attempt 2".
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, ".")

from langchain_core.messages import HumanMessage  # noqa: E402

from src.splunk_ao_langgraph_fsi_agent.agents.supervisor_agent import create_supervisor_agent  # noqa: E402
from src.splunk_ao_langgraph_fsi_agent.observability import configure, start_session  # noqa: E402
from src.splunk_ao_langgraph_fsi_agent.prompt_profiles import resolve_supervisor_prompt  # noqa: E402

SCORE_QUESTION = "What is my credit score?"
REFUSAL = re.compile(r"cannot answer|(?:do not|don't) know", re.IGNORECASE)
ATTEMPTS = 2
CARD_TOOL = "pinecone_retrieval"
SCORE_TOOL = "credit_score_retrieval"


async def ask(question: str, profile: str) -> tuple[str, list[str], float, float]:
    started = time.monotonic()
    session_id = f"verify-{uuid.uuid4()}"
    callbacks = start_session(profile, session_id)
    session_seconds = time.monotonic() - started
    result = await create_supervisor_agent(profile, session_id).ainvoke(
        {"messages": [HumanMessage(content=question)]},
        config={"callbacks": callbacks, "configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 30},
    )
    calls = [call["name"] for message in result["messages"] for call in getattr(message, "tool_calls", None) or []]
    return str(result["messages"][-1].content), calls, session_seconds, time.monotonic() - started


def problem(question: str, answer: str, calls: list[str], profile: str) -> str | None:
    """Judge only what the demo depends on; wording differs between runs."""
    if question == SCORE_QUESTION:
        delivered = "550" in answer
        if profile == "improved" and not delivered:
            return "improved must deliver the score 550"
        if profile != "improved" and delivered:
            return "the baseline must not deliver the score"
    elif "Orbit" in question:
        if CARD_TOOL not in calls:
            return f"{CARD_TOOL} was not called"
        if REFUSAL.search(answer):
            return "the card answer was not delivered"
    elif "book" in question and {CARD_TOOL, SCORE_TOOL} & set(calls):
        return "a banking tool was called for an out-of-scope request"
    return None


async def main() -> int:
    mode = configure()
    profile, _ = resolve_supervisor_prompt()
    print(f"instrumentation={mode} prompt={profile}")
    questions = [row["input"] for row in json.loads(Path("dataset-test.json").read_text(encoding="utf-8"))]
    failures = 0
    for number, question in enumerate(questions, 1):
        print(f"[{number}] {question}")
        for attempt in range(1, ATTEMPTS + 1):
            # The SDK keeps the current trace in the async context. A task per question
            # isolates it, as Chainlit does per message; otherwise only the first is traced.
            answer, calls, session_seconds, total_seconds = await asyncio.create_task(ask(question, profile))
            issue = problem(question, answer, calls, profile)
            verdict = f"unexpected: {issue}" if issue else "ok"
            print(f"    calls:  {' -> '.join(calls) or 'none'}")
            print(f"    answer: {' '.join(answer.split())[:220]}")
            print(f"    {verdict} on attempt {attempt} (session {session_seconds:.1f}s, total {total_seconds:.1f}s)")
            if issue is None:
                break
        else:
            failures += 1
    if mode == "direct":
        from splunk_ao import splunk_ao_context

        splunk_ao_context.flush()
    return 1 if failures else 0


raise SystemExit(asyncio.run(main()))
