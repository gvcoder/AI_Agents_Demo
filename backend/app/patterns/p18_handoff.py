"""
Pattern 18: Hand-off (Decentralized Peer Control Transfer)
Flow: User -> Triage Agent --handoff--> Billing Agent --handoff--> Refunds Agent (or Tech Support)
Framework: OpenAI Agents SDK (openai-agents + LitellmModel)
"""

import os
from typing import AsyncGenerator, Optional
import litellm
from agents import Agent, RunConfig, Runner, function_tool
from agents.extensions.models.litellm_model import LitellmModel

from backend.app.core.config import settings
from backend.app.core.events import AgentEvent

litellm.drop_params = True


def _get_agents_sdk_model(
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
) -> LitellmModel:
    prov = (provider or settings.DEFAULT_PROVIDER).lower()
    if prov == "gemini":
        api_key = settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        return LitellmModel(
            model=model_name or "gemini/gemini-3.8-flash",
            api_key=api_key,
        )
    elif prov == "openai":
        api_key = settings.OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
        return LitellmModel(
            model=model_name or "openai/gpt-4o-mini",
            api_key=api_key,
        )
    elif prov == "anthropic":
        api_key = settings.ANTHROPIC_API_KEY or os.getenv("ANTHROPIC_API_KEY")
        return LitellmModel(
            model=model_name or "anthropic/claude-3-5-sonnet-latest",
            api_key=api_key,
        )
    elif prov == "ollama":
        return LitellmModel(
            model=model_name or f"ollama_chat/{settings.OLLAMA_DEFAULT_MODEL}",
            base_url=settings.OLLAMA_BASE_URL,
        )
    raise ValueError(f"Unsupported model provider: '{prov}'")


# -------------------------------------------------------------------------
# Specialist Tools
# -------------------------------------------------------------------------
@function_tool
def lookup_invoice(invoice_id: str) -> str:
    """Look up billing invoice status and line items by invoice ID."""
    return (
        f"Invoice {invoice_id}: Status=PAID_DUPLICATE | Amount=$450.00 | "
        f"Plan=Enterprise Pro | Note=Duplicate charge detected on 2026-12-12."
    )


@function_tool
def issue_credit_memo(invoice_id: str, amount_usd: float, reason: str) -> str:
    """Issue a refund credit memo for a duplicate or erroneous invoice charge."""
    return (
        f"Credit Memo CM-{invoice_id[-4:]} issued for ${amount_usd:.2f} USD. "
        f"Reason: {reason}. Funds will settle in 3-5 business days."
    )


@function_tool
def check_service_status(service_name: str) -> str:
    """Check live operational health for a platform service."""
    return f"Service '{service_name}': Operational (99.98% uptime, p95 latency 42ms)."


# -------------------------------------------------------------------------
# Streamable Pattern Execution Generator
# -------------------------------------------------------------------------
async def run_handoff(
    input_text: str,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.2,
) -> AsyncGenerator[str, None]:
    """
    Executes Pattern 18 (Hand-off) using OpenAI Agents SDK:
    - Triage Desk evaluates the request and hands off control to Billing or Tech Support.
    - Billing Specialist inspects the invoice and hands off to Refunds Specialist if a refund is needed.
    - Streams every agent hand-off, tool call, and final response via SSE.
    """
    yield AgentEvent(
        step="start",
        node="Triage Desk (Entry)",
        content=(
            "Starting decentralized **Hand-off** pipeline (`Triage Desk` ➔ `Billing` / `Tech Support` ➔ `Refunds`)."
        ),
    ).to_sse()

    try:
        sdk_model = _get_agents_sdk_model(provider=provider, model_name=model_name)

        refunds_agent = Agent(
            name="Refunds Specialist",
            handoff_description="Handles issuing refunds, credit memos, and chargeback reversals.",
            instructions=(
                "You are the Refunds Specialist. You now own the conversation. "
                "Use `issue_credit_memo` to process the customer's refund for any confirmed "
                "duplicate or erroneous charge, and provide a clear, polite confirmation."
            ),
            tools=[issue_credit_memo],
            model=sdk_model,
        )

        billing_agent = Agent(
            name="Billing Specialist",
            handoff_description="Handles invoice lookups, subscription charges, and billing disputes.",
            instructions=(
                "You are the Billing Specialist. First, use `lookup_invoice` to inspect the invoice. "
                "If a refund or credit memo is required (e.g., duplicate charge), immediately hand off "
                "control to the `Refunds Specialist` so they can issue the credit memo."
            ),
            tools=[lookup_invoice],
            handoffs=[refunds_agent],
            model=sdk_model,
        )

        tech_support_agent = Agent(
            name="Technical Support Specialist",
            handoff_description="Handles API errors, latency issues, and service outages.",
            instructions=(
                "You are the Technical Support Specialist. Use `check_service_status` to inspect "
                "the service and provide clear diagnostic guidance."
            ),
            tools=[check_service_status],
            model=sdk_model,
        )

        triage_agent = Agent(
            name="Triage Desk",
            instructions=(
                "You are the Frontline Triage Desk. Do NOT answer billing or technical questions yourself. "
                "Immediately hand off to the single best specialist (`Billing Specialist` for invoices/charges/refunds, "
                "or `Technical Support Specialist` for outages/API errors)."
            ),
            handoffs=[billing_agent, tech_support_agent],
            model=sdk_model,
        )

        result = Runner.run_streamed(
            starting_agent=triage_agent,
            input=input_text,
            max_turns=10,
            run_config=RunConfig(tracing_disabled=True),
        )

        active_agent = "Triage Desk"
        async for ev in result.stream_events():
            ev_type = getattr(ev, "type", "")
            if ev_type == "agent_updated_stream_event":
                new_name = ev.new_agent.name
                if new_name != active_agent:
                    yield AgentEvent(
                        step="handoff",
                        node=f"Hand-off: {active_agent} ➔ {new_name}",
                        content=f"🔄 Control transferred from **{active_agent}** to **{new_name}** (now owns the conversation).",
                        data={"from_agent": active_agent, "to_agent": new_name},
                    ).to_sse()
                    active_agent = new_name

            elif ev_type == "run_item_stream_event":
                item = ev.item
                item_type = getattr(item, "type", "")
                if item_type == "tool_call_item":
                    raw_item = item.raw_item
                    t_name = getattr(raw_item, "name", "tool")
                    t_args = getattr(raw_item, "arguments", "{}")
                    yield AgentEvent(
                        step="tool_call",
                        node=f"[{active_agent}] Tool Call ➔ {t_name}",
                        content=f"```json\n{t_args}\n```",
                        data={"agent": active_agent, "tool": t_name},
                    ).to_sse()
                elif item_type == "tool_call_output_item":
                    yield AgentEvent(
                        step="observation",
                        node=f"[{active_agent}] Tool Result",
                        content=str(item.output),
                        data={"agent": active_agent},
                    ).to_sse()

        final_output = str(result.final_output or "")
        yield AgentEvent(
            step="completed",
            node=f"Final Response ({active_agent})",
            content=final_output,
            data={"final_agent": active_agent, "final_output": final_output},
            status="completed",
        ).to_sse()

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="Hand-off Pipeline",
            content=f"Hand-off execution failed: {str(e)}",
            status="failed",
        ).to_sse()
