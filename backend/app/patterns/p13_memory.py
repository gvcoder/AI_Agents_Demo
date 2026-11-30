"""
Pattern 13: Memory (Short-Term Thread Context + Long-Term Persistent Store)
Flow: Input -> [Short-Term Buffer + Long-Term Store Recall] -> Agent -> Extract & Write New Memories -> out
Framework: LangGraph (MemorySaver Checkpointer + InMemoryStore)
"""

import json
import uuid
from typing import Annotated, Any, AsyncGenerator, Dict, List, Optional, TypedDict
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field

from backend.app.core.events import AgentEvent
from backend.app.core.llm_factory import extract_text, get_chat_model


# -------------------------------------------------------------------------
# Global Dual-Tier Memory Instances (Persist across API requests)
# -------------------------------------------------------------------------
_CHECKPOINTER = MemorySaver()
_LONG_TERM_STORE = InMemoryStore()
_SEEDED_USERS = set()


def _ensure_seed_memories(user_id: str) -> None:
    """Seed initial long-term profile facts for demo clarity on first run."""
    if user_id in _SEEDED_USERS:
        return
    ns = ("memories", user_id)
    existing = _LONG_TERM_STORE.search(ns)
    if not existing:
        _LONG_TERM_STORE.put(ns, "profile_role", {"fact": "User is a Staff Backend Engineer."})
        _LONG_TERM_STORE.put(
            ns,
            "profile_stack",
            {"fact": "Primary tech stack is Python, FastAPI, PostgreSQL, and LangGraph."},
        )
    _SEEDED_USERS.add(user_id)


# -------------------------------------------------------------------------
# Structured Memory Extraction Schema
# -------------------------------------------------------------------------
class MemoryFact(BaseModel):
    key: str = Field(description="Short snake_case identifier, e.g. 'dietary_preference' or 'budget'.")
    fact: str = Field(description="Concise, durable fact or preference about the user.")


class ExtractedMemories(BaseModel):
    facts: List[MemoryFact] = Field(
        default_factory=list,
        description="New durable facts/preferences worth saving to long-term memory.",
    )


# -------------------------------------------------------------------------
# LangGraph State Definition
# -------------------------------------------------------------------------
class MemoryAgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]
    user_id: str
    recalled_long_term: List[str]
    written_memories: List[Dict[str, str]]
    latest_answer: str


# -------------------------------------------------------------------------
# Graph Builder
# -------------------------------------------------------------------------
def _build_memory_graph(llm):
    async def recall_node(state: MemoryAgentState, store: BaseStore) -> Dict[str, Any]:
        ns = ("memories", state["user_id"])
        items = store.search(ns)
        recalled = [
            f"[{item.key}] {item.value.get('fact', str(item.value))}"
            for item in items
        ]
        return {"recalled_long_term": recalled}

    async def agent_node(state: MemoryAgentState) -> Dict[str, Any]:
        long_term_ctx = (
            "\n".join(f"- {m}" for m in state["recalled_long_term"])
            if state["recalled_long_term"]
            else "None yet."
        )
        # Keep short-term window to last 8 messages for bounded context
        short_term_window = state["messages"][-8:]
        system_msg = SystemMessage(
            content=(
                "You are a Personalized AI Assistant with dual-tier memory.\n\n"
                f"Long-Term Recalled Facts for `{state['user_id']}`:\n{long_term_ctx}\n\n"
                "Use both the short-term conversation history and the long-term recalled facts "
                "to give a tailored, accurate response."
            )
        )
        res = await llm.ainvoke([system_msg, *short_term_window])
        answer_text = extract_text(res.content)
        return {
            "messages": [AIMessage(content=answer_text)],
            "latest_answer": answer_text,
        }

    async def write_memory_node(state: MemoryAgentState, store: BaseStore) -> Dict[str, Any]:
        last_user_msg = ""
        for m in reversed(state["messages"]):
            if isinstance(m, HumanMessage):
                last_user_msg = extract_text(m.content)
                break

        extract_prompt = [
            SystemMessage(
                content=(
                    "Extract ONLY new, durable facts or preferences explicitly stated in the user's "
                    "latest message (e.g. location, budget, dietary preference, project, role). "
                    "If there are none, return an empty list."
                )
            ),
            HumanMessage(content=f"User Message:\n{last_user_msg}"),
        ]

        extracted: Optional[ExtractedMemories] = None
        try:
            structured = llm.with_structured_output(ExtractedMemories)
            extracted = await structured.ainvoke(extract_prompt)
        except Exception:
            fallback_prompt = [
                SystemMessage(
                    content=(
                        "Extract durable user facts/preferences as JSON: "
                        '{"facts": [{"key": "...", "fact": "..."}]}'
                    )
                ),
                extract_prompt[1],
            ]
            try:
                raw = extract_text((await llm.ainvoke(fallback_prompt)).content).strip()
                if "```json" in raw:
                    raw = raw.split("```json")[1].split("```")[0].strip()
                elif "```" in raw:
                    raw = raw.split("```")[1].split("```")[0].strip()
                extracted = ExtractedMemories.model_validate(json.loads(raw))
            except Exception:
                extracted = ExtractedMemories(facts=[])

        ns = ("memories", state["user_id"])
        written: List[Dict[str, str]] = []
        for item in extracted.facts:
            key = item.key.strip().lower().replace(" ", "_") or f"fact_{uuid.uuid4().hex[:6]}"
            store.put(ns, key, {"fact": item.fact})
            written.append({"key": key, "fact": item.fact})

        return {"written_memories": written}

    builder = StateGraph(MemoryAgentState)
    builder.add_node("recall_memory", recall_node)
    builder.add_node("agent", agent_node)
    builder.add_node("write_memory", write_memory_node)

    builder.add_edge(START, "recall_memory")
    builder.add_edge("recall_memory", "agent")
    builder.add_edge("agent", "write_memory")
    builder.add_edge("write_memory", END)

    return builder.compile(checkpointer=_CHECKPOINTER, store=_LONG_TERM_STORE)


# -------------------------------------------------------------------------
# Streamable Pattern Execution Generator
# -------------------------------------------------------------------------
async def run_memory(
    input_text: str,
    user_id: str = "alex_dev",
    thread_id: str = "session_1",
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.2,
) -> AsyncGenerator[str, None]:
    """
    Executes Pattern 13 (Memory) using LangGraph's dual-tier memory:
    - Short-term conversational context via MemorySaver checkpointer (`thread_id`).
    - Long-term persistent store via InMemoryStore (`user_id` namespace).
    """
    _ensure_seed_memories(user_id)

    yield AgentEvent(
        step="start",
        node="Memory Context",
        content=(
            f"Initialized Dual-Tier Memory for user **`{user_id}`** "
            f"(short-term thread: **`{thread_id}`**)."
        ),
        data={"user_id": user_id, "thread_id": thread_id},
    ).to_sse()

    llm = get_chat_model(provider=provider, model_name=model_name, temperature=temperature)
    graph = _build_memory_graph(llm)

    config = {"configurable": {"thread_id": thread_id}}
    input_state: MemoryAgentState = {
        "messages": [HumanMessage(content=input_text)],
        "user_id": user_id,
        "recalled_long_term": [],
        "written_memories": [],
        "latest_answer": "",
    }

    latest_answer = ""
    try:
        async for update in graph.astream(input_state, config=config, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "recall_memory":
                    recalled = node_output.get("recalled_long_term", [])
                    recalled_md = "\n".join(f"- {r}" for r in recalled) or "- None"
                    yield AgentEvent(
                        step="memory_recall",
                        node="Long-Term Store Recall",
                        content=f"🧠 **Recalled {len(recalled)} Long-Term Fact(s):**\n{recalled_md}",
                        data={"recalled": recalled},
                    ).to_sse()

                elif node_name == "agent":
                    latest_answer = node_output.get("latest_answer", "")
                    yield AgentEvent(
                        step="step_complete",
                        node="Memory-Grounded Agent",
                        content=latest_answer,
                        data={"answer": latest_answer},
                    ).to_sse()

                elif node_name == "write_memory":
                    written = node_output.get("written_memories", [])
                    written_md = (
                        "\n".join(f"- **`{w['key']}`**: {w['fact']}" for w in written)
                        if written
                        else "- No new durable facts detected."
                    )
                    yield AgentEvent(
                        step="memory_write",
                        node="Long-Term Store Write",
                        content=f"💾 **Persisted {len(written)} New Fact(s) to Store:**\n{written_md}",
                        data={"written": written},
                    ).to_sse()

        yield AgentEvent(
            step="completed",
            node="Output (Memory Updated)",
            content=latest_answer,
            data={"final_output": latest_answer},
            status="completed",
        ).to_sse()

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="Memory Graph",
            content=f"Memory execution failed: {str(e)}",
            status="failed",
        ).to_sse()
