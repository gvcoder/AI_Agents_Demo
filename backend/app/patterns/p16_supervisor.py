"""
Pattern 16: Supervisor (Central Coordinator Routing to Specialist Agents)
Flow: Supervisor <-> [Researcher | Coder | Writer] -> Results Flow Back Up -> Supervisor (FINISH) -> out
Framework: LangGraph
"""

import json
import operator
from typing import Annotated, Any, AsyncGenerator, Dict, List, Literal, Optional, TypedDict
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from backend.app.core.events import AgentEvent
from backend.app.core.llm_factory import extract_text, get_chat_model


# -------------------------------------------------------------------------
# Structured Supervisor Routing Schema
# -------------------------------------------------------------------------
class SupervisorDecision(BaseModel):
    next_agent: Literal["researcher", "coder", "writer", "FINISH"] = Field(
        description="Which specialist agent should act next, or 'FINISH' if all required parts are complete."
    )
    instruction: str = Field(
        description="Concrete task instruction for the selected specialist, or final synthesis summary if FINISH."
    )
    rationale: str = Field(description="Brief explanation for routing to this specialist or finishing.")


# -------------------------------------------------------------------------
# LangGraph State Definition
# -------------------------------------------------------------------------
class SupervisorState(TypedDict):
    input_text: str
    target_format: str
    next_agent: str
    task_instruction: str
    rationale: str
    agent_outputs: Annotated[List[Dict[str, str]], operator.add]
    turn_count: int
    max_turns: int
    final_output: str


# -------------------------------------------------------------------------
# Graph Builder
# -------------------------------------------------------------------------
def _build_supervisor_graph(llm):
    async def supervisor_node(state: SupervisorState) -> Dict[str, Any]:
        completed_summary = (
            "\n\n".join(
                f"### [{item['agent'].upper()}]\n{item['output']}"
                for item in state["agent_outputs"]
            )
            if state["agent_outputs"]
            else "None yet."
        )
        already_ran = [item["agent"] for item in state["agent_outputs"]]

        # Force finish if max turns reached
        if state["turn_count"] >= state["max_turns"]:
            next_agent = "FINISH"
            instruction = "Reached max supervisor turns; synthesize final deliverable."
            rationale = "Turn limit reached."
        else:
            prompt = [
                SystemMessage(
                    content=(
                        "You are a Central Engineering Supervisor managing 3 specialists:\n"
                        "- `researcher`: analyzes requirements, architecture trade-offs, and edge cases.\n"
                        "- `coder`: writes clean, production-grade code snippets, schemas, or APIs.\n"
                        "- `writer`: drafts polished documentation, rollout steps, or executive briefs.\n\n"
                        "Route to the next needed specialist (avoid repeating the same specialist unnecessarily), "
                        "or choose `FINISH` once you have enough material to deliver a complete answer."
                    )
                ),
                HumanMessage(
                    content=(
                        f"User Request:\n{state['input_text']}\n\n"
                        f"Specialists Completed So Far: {already_ran}\n\n"
                        f"Collected Specialist Outputs:\n{completed_summary}"
                    )
                ),
            ]

            decision: Optional[SupervisorDecision] = None
            try:
                structured = llm.with_structured_output(SupervisorDecision)
                decision = await structured.ainvoke(prompt)
            except Exception:
                fallback_prompt = [
                    SystemMessage(
                        content=(
                            "Respond ONLY with valid JSON: "
                            '{"next_agent": "researcher"|"coder"|"writer"|"FINISH", '
                            '"instruction": "...", "rationale": "..."}'
                        )
                    ),
                    prompt[1],
                ]
                raw = extract_text((await llm.ainvoke(fallback_prompt)).content).strip()
                if "```json" in raw:
                    raw = raw.split("```json")[1].split("```")[0].strip()
                elif "```" in raw:
                    raw = raw.split("```")[1].split("```")[0].strip()
                decision = SupervisorDecision.model_validate(json.loads(raw))

            next_agent = decision.next_agent
            instruction = decision.instruction
            rationale = decision.rationale

        if next_agent == "FINISH":
            synth_prompt = [
                SystemMessage(
                    content=(
                        f"You are the Central Supervisor. Combine all specialist outputs into a "
                        f"cohesive, well-structured **{state['target_format']}**."
                    )
                ),
                HumanMessage(
                    content=(
                        f"Original Request:\n{state['input_text']}\n\n"
                        f"Specialist Findings:\n{completed_summary}"
                    )
                ),
            ]
            final_res = await llm.ainvoke(synth_prompt)
            return {
                "next_agent": "FINISH",
                "task_instruction": instruction,
                "rationale": rationale,
                "final_output": extract_text(final_res.content),
            }

        return {
            "next_agent": next_agent,
            "task_instruction": instruction,
            "rationale": rationale,
            "turn_count": state["turn_count"] + 1,
        }

    def _make_specialist(role_key: str, role_title: str, role_guidance: str):
        async def specialist_node(state: SupervisorState) -> Dict[str, Any]:
            prompt = [
                SystemMessage(
                    content=(
                        f"You are the **{role_title}** specialist reporting to the Supervisor.\n"
                        f"{role_guidance}\n"
                        "Keep your deliverable focused, crisp, and directly useful for the supervisor."
                    )
                ),
                HumanMessage(
                    content=(
                        f"Overall Request:\n{state['input_text']}\n\n"
                        f"Supervisor's Assignment for You:\n{state['task_instruction']}"
                    )
                ),
            ]
            res = await llm.ainvoke(prompt)
            return {
                "agent_outputs": [
                    {"agent": role_key, "title": role_title, "output": extract_text(res.content)}
                ]
            }

        return specialist_node

    def route_from_supervisor(state: SupervisorState) -> str:
        nxt = state.get("next_agent", "FINISH")
        if nxt in {"researcher", "coder", "writer"}:
            return nxt
        return END

    builder = StateGraph(SupervisorState)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node(
        "researcher",
        _make_specialist(
            "researcher",
            "Researcher",
            "Analyze requirements, architectural trade-offs, risks, and key constraints.",
        ),
    )
    builder.add_node(
        "coder",
        _make_specialist(
            "coder",
            "Coder",
            "Provide concrete, clean, production-ready code, schemas, or API definitions.",
        ),
    )
    builder.add_node(
        "writer",
        _make_specialist(
            "writer",
            "Technical Writer",
            "Draft clear, structured documentation, rollout steps, or executive summaries.",
        ),
    )

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        ["researcher", "coder", "writer", END],
    )
    builder.add_edge("researcher", "supervisor")
    builder.add_edge("coder", "supervisor")
    builder.add_edge("writer", "supervisor")

    return builder.compile()


# -------------------------------------------------------------------------
# Streamable Pattern Execution Generator
# -------------------------------------------------------------------------
async def run_supervisor(
    input_text: str,
    target_format: str = "Executive Brief",
    max_turns: int = 5,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.2,
) -> AsyncGenerator[str, None]:
    """
    Executes Pattern 16 (Supervisor) using LangGraph and streams each routing
    decision and specialist deliverable in real time via SSE.
    """
    yield AgentEvent(
        step="start",
        node="Supervisor Team",
        content=(
            f"Initialized Central Supervisor managing `[Researcher, Coder, Writer]` "
            f"(max {max_turns} delegations, format: **{target_format}**)."
        ),
        data={"max_turns": max_turns, "target_format": target_format},
    ).to_sse()

    llm = get_chat_model(provider=provider, model_name=model_name, temperature=temperature)
    graph = _build_supervisor_graph(llm)

    initial_state: SupervisorState = {
        "input_text": input_text,
        "target_format": target_format,
        "next_agent": "",
        "task_instruction": "",
        "rationale": "",
        "agent_outputs": [],
        "turn_count": 0,
        "max_turns": max_turns,
        "final_output": "",
    }

    try:
        async for update in graph.astream(initial_state, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "supervisor":
                    nxt = node_output.get("next_agent", "")
                    if nxt == "FINISH":
                        final_out = node_output.get("final_output", "")
                        yield AgentEvent(
                            step="completed",
                            node="Supervisor (Final Synthesis)",
                            content=final_out,
                            data={"final_output": final_out},
                            status="completed",
                        ).to_sse()
                    else:
                        yield AgentEvent(
                            step="route_decided",
                            node=f"Supervisor ➔ {nxt.title()}",
                            content=(
                                f"**Assigned to `{nxt}`**\n"
                                f"- **Rationale:** {node_output.get('rationale', '')}\n"
                                f"- **Instruction:** {node_output.get('task_instruction', '')}"
                            ),
                            data={"next_agent": nxt},
                        ).to_sse()

                elif node_name in {"researcher", "coder", "writer"}:
                    for item in node_output.get("agent_outputs", []):
                        yield AgentEvent(
                            step="step_complete",
                            node=f"Specialist: {item['title']}",
                            content=item["output"],
                            data=item,
                        ).to_sse()

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="Supervisor Graph",
            content=f"Supervisor execution failed: {str(e)}",
            status="failed",
        ).to_sse()
