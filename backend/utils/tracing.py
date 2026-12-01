"""
backend/utils/tracing.py
Optional LangSmith tracing for Dasom.

Tracing is OFF unless LANGSMITH_TRACING=true.  When it is off, every helper
here is a no-op and the @traceable decorators pass calls straight through.

Privacy
───────
Dasom keeps conflict data in memory only and promises it disappears when the
server restarts.  Traces are stored by LangSmith, so when tracing is on, trace
inputs and outputs are HIDDEN by default:

    LANGSMITH_HIDE_INPUTS=true
    LANGSMITH_HIDE_OUTPUTS=true

LangSmith then receives span names, timings, token counts, errors and the
metadata set below, but not the conversation text.  Set both variables to
false only when running synthetic scenarios (see scripts/run_traced_simulation.py).

Public API
──────────
traceable            — langsmith's decorator, re-exported
TRACING_ENABLED      — True when LANGSMITH_TRACING=true
wrap_gemini_client   — wraps a google-genai client so each Gemini call becomes an LLM span
tag_run(**metadata)  — attach metadata (e.g. session_id) to the current span
join_chunks          — reduce_fn that joins streamed string chunks into one string
messages_inputs      — process_inputs that folds system_prompt into a chat-style messages list
documents_outputs    — process_outputs that renders retrieval hits as LangSmith documents
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Sequence

from dotenv import load_dotenv

_ROOT = Path(__file__).parent.parent.parent
# Load .env first so LANGSMITH_* values are visible before langsmith is imported.
load_dotenv(_ROOT / ".env")

# Safe defaults.  setdefault() never overrides a value the user set explicitly.
os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
os.environ.setdefault("LANGSMITH_PROJECT", "dasom")

from langsmith import traceable  # noqa: E402
from langsmith.run_helpers import get_current_run_tree  # noqa: E402

TRACING_ENABLED: bool = os.environ.get("LANGSMITH_TRACING", "").strip().lower() == "true"

__all__ = [
    "traceable",
    "TRACING_ENABLED",
    "wrap_gemini_client",
    "tag_run",
    "join_chunks",
    "messages_inputs",
    "documents_outputs",
]


def wrap_gemini_client(client: Any) -> Any:
    """
    Return the google-genai client, patched so every generate_content(_stream)
    call is recorded as an LLM span with token usage.  No-op when tracing is off.
    (langsmith's wrap_gemini is currently marked beta.)
    """
    if not TRACING_ENABLED:
        return client
    from langsmith.wrappers import wrap_gemini

    return wrap_gemini(client, tracing_extra={"tags": ["dasom", "vertex-ai"]})


def tag_run(**metadata: Any) -> None:
    """
    Attach metadata to the span that is currently running.
    Use session_id=... on root spans so LangSmith groups a session's runs
    into one thread.  Never raises.
    """
    if not TRACING_ENABLED:
        return
    try:
        run = get_current_run_tree()
        if run is not None:
            run.metadata.update(metadata)
    except Exception:
        pass


def join_chunks(chunks: Sequence[Any]) -> str:
    """reduce_fn for traced async generators that stream str tokens."""
    return "".join(c for c in chunks if isinstance(c, str))


def messages_inputs(inputs: dict) -> dict:
    """
    process_inputs for LLM spans whose arguments are (messages, system_prompt).
    Produces a single chat-style `messages` list so the span opens cleanly in
    the LangSmith playground.
    """
    system = inputs.get("system_prompt") or ""
    messages = list(inputs.get("messages") or [])
    return {"messages": ([{"role": "system", "content": system}] if system else []) + messages}


def documents_outputs(outputs: Any) -> dict:
    """
    process_outputs for retriever spans.  Converts the list of
    {"text", "source", "distance"} hits into LangSmith's document shape.
    """
    hits = outputs.get("output", outputs) if isinstance(outputs, dict) else outputs
    if not isinstance(hits, list):
        return {"output": hits}
    return {
        "documents": [
            {
                "page_content": h.get("text", ""),
                "metadata": {"source": h.get("source"), "distance": h.get("distance")},
            }
            for h in hits
            if isinstance(h, dict)
        ]
    }
