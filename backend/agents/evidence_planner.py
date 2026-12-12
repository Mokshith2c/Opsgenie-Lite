"""Single-investigator tool loop with an explicitly labelled no-LLM fallback."""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from ..tools.registry import compact, execute_tool, openai_tool_schemas

MAX_LLM_STEPS = 8


def _classify_llm_error(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "ratelimit" in name or "429" in msg or "rate limit" in msg:
        return "rate_limit"
    if "timeout" in name or "timed out" in msg:
        return "timeout"
    if "auth" in name or "401" in msg or "api_key" in msg:
        return "auth_error"
    if "badrequest" in name:
        return "invalid_request"
    if "not configured" in msg or "unavailable" in msg:
        return "unconfigured"
    return "api_or_loop_error"

_SYSTEM = (
    "You are the single incident-investigation assistant for a simulated data center. Choose the "
    "read-only tools that are relevant to this case; do not call every tool by habit. The initial "
    "server snapshot is already provided as context. Compare with similar historical incidents before "
    "concluding, then use a runbook when it helps. Never invent metrics, alerts, sensor readings, or "
    "history. A root cause is a hypothesis, not a confirmed fact. After gathering evidence, return only "
    "JSON with keys summary, possible_cause, category, confidence, and evidence_refs. Use a concise "
    "summary, one supported possible cause, a category from the supplied runbooks, a numeric confidence "
    "between 0 and 1, and evidence_refs containing only tool names whose results support the cause. "
    "If the evidence is insufficient, use category 'unknown', confidence 0, and an empty evidence_refs."
)


# Single source for LLM call parameters (also recorded with cached evaluation runs)
LLM_TEMPERATURE = 0.1
LLM_MAX_COMPLETION_TOKENS = 500
LLM_TIMEOUT_SECONDS = 20.0


def default_llm_factory(settings: Any) -> Optional[Any]:
    if not getattr(settings, "groq_api_key", ""):
        return None
    from langchain_groq import ChatGroq
    return ChatGroq(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        temperature=LLM_TEMPERATURE,
        max_tokens=None,
        model_kwargs={"max_completion_tokens": LLM_MAX_COMPLETION_TOKENS},
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=0,
    )


def _run_tool(name: str, args: dict[str, Any], ctx: dict[str, Any], bundle: dict[str, Any],
              calls: list[dict[str, Any]], planner: str) -> dict[str, Any]:
    result = execute_tool(name, args or {}, ctx, bundle)
    if "error" not in result:
        bundle[name] = result
    calls.append({"tool": name, "args": args or {}, "planner": planner,
                  "ok": "error" not in result, "result_preview": compact(result, 240)})
    progress = ctx.get("progress")
    if progress:
        try:
            progress({"stage": "tool", "status": "done" if "error" not in result else "failed",
                      "detail": name, "planner": planner})
        except Exception:
            pass
    return result


def _llm_loop(llm_factory: Callable[[Any], Any], ctx: dict[str, Any], summary: str,
              bundle: dict[str, Any], calls: list[dict[str, Any]]) -> Optional[str]:
    from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

    llm = llm_factory(ctx["settings"])
    if llm is None:
        raise RuntimeError("LLM unavailable")
    bound = llm.bind_tools(openai_tool_schemas())
    msgs: list[Any] = [SystemMessage(content=_SYSTEM), HumanMessage(content=summary)]
    final_text: Optional[str] = None
    asked_for_final = False
    for _ in range(MAX_LLM_STEPS):
        active_model = llm if asked_for_final else bound
        try:
            resp = active_model.invoke(msgs)
        except Exception as exc:
            if _classify_llm_error(exc) == "rate_limit":
                # Single bounded retry on transient 429 before cleanly falling back
                time.sleep(1.0)
                resp = active_model.invoke(msgs)
            else:
                raise
        msgs.append(resp)
        tool_calls = [] if asked_for_final else (getattr(resp, "tool_calls", None) or [])
        if tool_calls:
            for tc in tool_calls:
                name = tc.get("name", "")
                result = _run_tool(name, tc.get("args") or {}, ctx, bundle, calls, "llm_tool_calling")
                msgs.append(ToolMessage(content=compact(result), tool_call_id=tc.get("id") or name))
            continue

        if "find_similar_incidents" not in bundle:
            result = _run_tool(
                "find_similar_incidents", {}, ctx, bundle, calls, "workflow_required"
            )
            msgs.append(
                HumanMessage(
                    content=(
                        "Historical comparison is required for every investigation. Use this result "
                        f"when relevant, then complete the evidence-based JSON analysis: {compact(result)}"
                    )
                )
            )
            asked_for_final = True
            continue

        if not asked_for_final:
            msgs.append(
                HumanMessage(
                    content=(
                        "Now provide the required JSON only. evidence_refs must be names of tools "
                        "whose actual results are present in this conversation. Do not cite unavailable tools."
                    )
                )
            )
            asked_for_final = True
            continue

        text = str(getattr(resp, "content", "")).strip()
        final_text = text or None
        break
    return final_text


def gather_evidence(ctx: dict[str, Any], summary: str, seed: dict[str, Any]) -> dict[str, Any]:
    """Return evidence and tool-call history, using rules only when the LLM is unavailable."""
    bundle: dict[str, Any] = {k: v for k, v in seed.items() if v is not None}
    calls: list[dict[str, Any]] = [
        {"tool": k, "args": {}, "planner": "server_snapshot", "ok": True, "result_preview": compact(v, 240)}
        for k, v in bundle.items()
    ]
    planner = "llm_tool_calling"
    llm_text: Optional[str] = None
    fallback_reason: Optional[str] = None
    factory = ctx.get("llm_factory") or default_llm_factory

    try:
        if factory is default_llm_factory and not getattr(ctx["settings"], "groq_api_key", ""):
            raise RuntimeError("LLM is not configured")
        llm_text = _llm_loop(factory, ctx, summary, bundle, calls)
        if llm_text is None:
            raise RuntimeError("LLM did not return a final analysis")
    except Exception as exc:  # fall back to the deterministic policy
        err_kind = _classify_llm_error(exc)
        # Never expose sensitive header/key fragments in fallback_reason
        fallback_reason = f"{err_kind} ({type(exc).__name__})"
        planner = "deterministic_fallback"

    if planner == "deterministic_fallback":
        for name in (
            "get_rack_status",
            "get_dependency_impact",
            "get_cross_machine_correlations",
            "find_similar_incidents",
        ):
            if name not in bundle:
                _run_tool(name, {}, ctx, bundle, calls, "deterministic_fallback")

    return {
        "bundle": bundle,
        "tool_calls": calls,
        "planner": planner,
        "llm_text": llm_text,
        "fallback_reason": fallback_reason,
    }
