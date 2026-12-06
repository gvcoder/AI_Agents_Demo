"""
Pattern 14: Human-in-the-Loop (HITL) — Native LangGraph Interrupt & Resume
Flow: Agent -> Prepare Sensitive Action -> interrupt() Breakpoint -> Human (Approve/Edit/Reject) -> Resume -> Execute/Abort
Framework: LangGraph (MemorySaver + interrupt + Command)
"""

import json
import uuid
from typing import Any, AsyncGenerator, Dict, Literal, Optional, TypedDict
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from backend.app.core.events import AgentEvent
from backend.app.core.llm_factory import extract_text, get_chat_model


# -------------------------------------------------------------------------
# Persistent Checkpointer for Pause / Resume across HTTP requests
# -------------------------------------------------------------------------
_HITL_CHECKPOINTER = MemorySaver()


# -------------------------------------------------------------------------
# Structured Pending Action Schema
# -------------------------------------------------------------------------
class PendingAction(BaseModel):
    action_type: str = Field(description="Category of irreversible action, e.g. 'wire_transfer', 'bulk_email', 'db_drop'.")
    target: str = Field(description="Recipient, vendor, table, or system affected.")
    amount_or_scope: str = Field(description="Dollar amount, record count, or blast radius.")
    risk_level: Literal["medium", "high", "critical"] = Field(description="Risk assessment.")
    rationale: str = Field(description="Why the agent proposes this action.")


class HITLState(TypedDict):
    input_text: str
    pending_action: Dict[str, Any]
    human_decision: str
    edited_details: str
    final_output: str


# -------------------------------------------------------------------------
# Graph Builder
# -------------------------------------------------------------------------
def _build_hitl_graph(llm):
    async def prepare_action_node(state: HITLState) -> Dict[str, Any]:
        prompt = [
            SystemMessage(
                content=(
                    "You are an Autonomous Operations Agent. Parse the user's request into a "
                    "concrete, structured high-stakes action proposal that requires human sign-off "
                    "before execution."
                )
            ),
            HumanMessage(content=state["input_text"]),
        ]

        action: Optional[PendingAction] = None
        try:
            structured = llm.with_structured_output(PendingAction)
            action = await structured.ainvoke(prompt)
        except Exception:
            fallback_prompt = [
                SystemMessage(
                    content=(
                        "Parse the request into JSON: "
                        '{"action_type": "...", "target": "...", "amount_or_scope": "...", '
                        '"risk_level": "high", "rationale": "..."}'
                    )
                ),
                prompt[1],
            ]
            raw = extract_text((await llm.ainvoke(fallback_prompt)).content).strip()
            if "```json" in raw:
                raw = raw.split("```json")[1].split("```")[0].strip()
            elif "```" in raw:
                raw = raw.split("```")[1].split("```")[0].strip()
            action = PendingAction.model_validate(json.loads(raw))

        return {"pending_action": action.model_dump()}

    async def human_approval_node(state: HITLState) -> Dict[str, Any]:
        # Execution pauses BEFORE this node via interrupt_before=["human_approval"].
        # When resumed, human_decision & edited_details are already populated in state.
        return {}

    async def execute_or_abort_node(state: HITLState) -> Dict[str, Any]:
        decision = state.get("human_decision", "reject").lower()
        action = state["pending_action"]
        edited = state.get("edited_details", "").strip()

        if decision == "reject":
            return {
                "final_output": (
                    f"🛑 **Action Rejected by Operator.**\n\n"
                    f"- Proposed Action: `{action['action_type']}` on `{action['target']}` "
                    f"({action['amount_or_scope']})\n"
                    f"- Status: Safely aborted. No external side effects occurred."
                )
            }

        effective_note = f"\n- **Operator Override / Edits:** {edited}" if edited else ""
        prompt = [
            SystemMessage(
                content=(
                    "You are an Operations Execution Logger. Confirm execution of the human-approved "
                    "action with a concise audit receipt summarizing what was executed and any operator edits."
                )
            ),
            HumanMessage(
                content=(
                    f"Approved Action: {json.dumps(action)}\n"
                    f"Decision: {decision}\n"
                    f"Operator Edits: {edited or 'None'}"
                )
            ),
        ]
        res = await llm.ainvoke(prompt)
        return {
            "final_output": (
                f"✅ **Action Executed After Human Approval (`{decision.upper()}`)**"
                f"{effective_note}\n\n{extract_text(res.content)}"
            )
        }

    builder = StateGraph(HITLState)
    builder.add_node("prepare_action", prepare_action_node)
    builder.add_node("human_approval", human_approval_node)
    builder.add_node("execute_or_abort", execute_or_abort_node)

    builder.add_edge(START, "prepare_action")
    builder.add_edge("prepare_action", "human_approval")
    builder.add_edge("human_approval", "execute_or_abort")
    builder.add_edge("execute_or_abort", END)

    return builder.compile(
        checkpointer=_HITL_CHECKPOINTER,
        interrupt_before=["human_approval"],
    )


# -------------------------------------------------------------------------
# Streamable Start & Resume Generators
# -------------------------------------------------------------------------
async def run_hitl_start(
    input_text: str,
    thread_id: Optional[str] = None,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.1,
) -> AsyncGenerator[str, None]:
    """
    Starts Pattern 14 (HITL) and pauses at the LangGraph `interrupt()` breakpoint.
    """
    tid = thread_id or f"hitl_{uuid.uuid4().hex[:8]}"

    yield AgentEvent(
        step="start",
        node="HITL Agent",
        content=f"Starting Human-in-the-Loop workflow (checkpoint thread: **`{tid}`**).",
        data={"thread_id": tid},
    ).to_sse()

    llm = get_chat_model(provider=provider, model_name=model_name, temperature=temperature)
    graph = _build_hitl_graph(llm)
    config = {"configurable": {"thread_id": tid}}

    initial_state: HITLState = {
        "input_text": input_text,
        "pending_action": {},
        "human_decision": "",
        "edited_details": "",
        "final_output": "",
    }

    try:
        async for update in graph.astream(initial_state, config=config, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "prepare_action":
                    pa = node_output.get("pending_action", {})
                    yield AgentEvent(
                        step="step_complete",
                        node="Proposed Sensitive Action",
                        content=(
                            f"- **Action:** `{pa.get('action_type')}`\n"
                            f"- **Target:** `{pa.get('target')}`\n"
                            f"- **Amount / Scope:** `{pa.get('amount_or_scope')}`\n"
                            f"- **Risk Level:** `{str(pa.get('risk_level', 'high')).upper()}`\n"
                            f"- **Rationale:** {pa.get('rationale')}"
                        ),
                        data={"pending_action": pa},
                    ).to_sse()

        state_snap = await graph.aget_state(config)
        if state_snap.next:
            pa = state_snap.values.get("pending_action", {})
            yield AgentEvent(
                step="hitl_interrupt",
                node="⏸️ Human Approval Breakpoint",
                content=(
                    f"Execution **paused** before irreversible action `{pa.get('action_type')}` "
                    f"on `{pa.get('target')}` ({pa.get('amount_or_scope')}).\n"
                    "Awaiting human **Approve**, **Edit**, or **Reject** decision to resume..."
                ),
                data={"thread_id": tid, "pending_action": pa},
                status="paused",
            ).to_sse()
            return

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="HITL Graph",
            content=f"HITL start failed: {str(e)}",
            status="failed",
        ).to_sse()


async def run_hitl_resume(
    thread_id: str,
    decision: Literal["approve", "edit", "reject"] = "approve",
    edited_details: str = "",
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.1,
) -> AsyncGenerator[str, None]:
    """
    Resumes a paused HITL LangGraph thread with `Command(resume=...)`.
    """
    yield AgentEvent(
        step="thought",
        node="Resuming Checkpoint",
        content=(
            f"Resuming thread **`{thread_id}`** with human decision: **`{decision.upper()}`**"
            + (f" (Edits: *{edited_details}*)" if edited_details else "")
        ),
        data={"thread_id": thread_id, "decision": decision},
    ).to_sse()

    llm = get_chat_model(provider=provider, model_name=model_name, temperature=temperature)
    graph = _build_hitl_graph(llm)
    config = {"configurable": {"thread_id": thread_id}}

    try:
        await graph.aupdate_state(
            config,
            {"human_decision": decision, "edited_details": edited_details},
        )
        final_output = ""
        async for update in graph.astream(None, config=config, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "execute_or_abort":
                    final_output = node_output.get("final_output", "")

        yield AgentEvent(
            step="completed",
            node="Audit Outcome",
            content=final_output or "Resumed and completed.",
            data={"thread_id": thread_id, "decision": decision, "final_output": final_output},
            status="completed",
        ).to_sse()

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="HITL Resume",
            content=f"HITL resume failed: {str(e)}",
            status="failed",
        ).to_sse()
