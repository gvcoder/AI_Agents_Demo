"""
Pattern 17: Hierarchical Teams (Multi-Tiered Executive Manager + Department Leads)
Flow: CEO / Manager Agent -> [Engineering Lead, Product/GTM Lead, Ops/Risk Auditor] -> Aggregated Rollup
Framework: CrewAI (Process.hierarchical)
"""

import asyncio
import os
import queue
import threading
from typing import Any, AsyncGenerator, Optional

from backend.app.core.config import settings
from backend.app.core.events import AgentEvent


def _build_crewai_llm(
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.2,
):
    from crewai import LLM

    prov = (provider or settings.DEFAULT_PROVIDER).lower()
    if prov == "gemini":
        api_key = settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        return LLM(
            model=model_name or "gemini/gemini-3.8-flash",
            api_key=api_key,
        )
    elif prov == "openai":
        api_key = settings.OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
        return LLM(
            model=model_name or "openai/gpt-4o-mini",
            api_key=api_key,
            temperature=temperature,
        )
    elif prov == "anthropic":
        api_key = settings.ANTHROPIC_API_KEY or os.getenv("ANTHROPIC_API_KEY")
        return LLM(
            model=model_name or "anthropic/claude-3-5-sonnet-latest",
            api_key=api_key,
            temperature=temperature,
        )
    elif prov == "ollama":
        return LLM(
            model=model_name or f"ollama/{settings.OLLAMA_DEFAULT_MODEL}",
            base_url=settings.OLLAMA_BASE_URL,
            temperature=temperature,
        )
    raise ValueError(f"Unsupported model provider: '{prov}'")


async def run_hierarchical_teams(
    input_text: str,
    target_format: str = "Executive Brief",
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.2,
) -> AsyncGenerator[str, None]:
    """
    Executes Pattern 17 (Hierarchical Teams) using CrewAI Process.hierarchical:
    - A top-level CEO Manager Agent delegates, reviews, and coordinates work
      across Engineering Lead, Product/GTM Lead, and Operations/Risk Auditor.
    - Streams each completed task output via `task_callback` in real time as SSE.
    """
    yield AgentEvent(
        step="start",
        node="Hierarchical Crew",
        content=(
            "Initializing CrewAI `Process.hierarchical` team:\n"
            "- **CEO / Executive Manager** (delegates & rolls up)\n"
            "- **Engineering & Architecture Lead**\n"
            "- **Product & GTM Strategy Lead**\n"
            "- **Operations & Risk Auditor**"
        ),
        data={"target_format": target_format},
    ).to_sse()

    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("CREWAI_STORAGE_DIR", "/tmp/crewai_storage")

    try:
        from crewai import Agent, Crew, Process, Task

        llm = _build_crewai_llm(
            provider=provider,
            model_name=model_name,
            temperature=temperature,
        )
    except Exception as e:
        yield AgentEvent(
            step="error",
            node="CrewAI Initialization",
            content=f"Failed to initialize CrewAI: {str(e)}",
            status="failed",
        ).to_sse()
        return

    event_queue: queue.Queue = queue.Queue()
    _DONE = object()

    def _on_task_complete(task_output: Any):
        agent_name = getattr(task_output, "agent", None) or "Specialist"
        raw_text = getattr(task_output, "raw", None) or str(task_output)
        event_queue.put(("task", {"agent": str(agent_name), "output": raw_text}))

    ceo_manager = Agent(
        role="CEO / Executive Program Director",
        goal=(
            "Coordinate the Engineering, Product/GTM, and Operations/Risk leads to produce "
            f"a cohesive, executive-ready {target_format}."
        ),
        backstory=(
            "You are a seasoned technology executive who delegates clear sub-problems to "
            "department leads, reviews their work for alignment, and synthesizes the final rollup."
        ),
        llm=llm,
        allow_delegation=True,
        verbose=False,
    )

    eng_lead = Agent(
        role="Engineering & Architecture Lead",
        goal="Define a scalable, secure technical architecture, stack, and delivery milestones.",
        backstory="Principal systems architect specializing in cloud-native microservices and reliability.",
        llm=llm,
        allow_delegation=False,
        verbose=False,
    )

    product_lead = Agent(
        role="Product & GTM Strategy Lead",
        goal="Define customer value proposition, pricing/packaging, and go-to-market launch plan.",
        backstory="Enterprise product strategist focused on B2B SaaS adoption and revenue impact.",
        llm=llm,
        allow_delegation=False,
        verbose=False,
    )

    ops_auditor = Agent(
        role="Operations & Risk Auditor",
        goal="Identify operational risks, compliance/security gaps, and concrete mitigation owners.",
        backstory="Enterprise risk and FinOps auditor ensuring production readiness.",
        llm=llm,
        allow_delegation=False,
        verbose=False,
    )

    t_eng = Task(
        description=(
            f"Analyze the initiative below and produce the technical architecture, key components, "
            f"and engineering delivery plan (concise bullet points):\n\n{input_text}"
        ),
        expected_output="Concise technical architecture & milestone plan.",
        agent=eng_lead,
    )

    t_product = Task(
        description=(
            f"Analyze the initiative below and produce the product positioning, target customer "
            f"tier, and GTM launch strategy (concise bullet points):\n\n{input_text}"
        ),
        expected_output="Concise product & GTM strategy.",
        agent=product_lead,
    )

    t_ops = Task(
        description=(
            f"Review the initiative below and list the top 3 operational/security risks with "
            f"concrete mitigations (concise bullet points):\n\n{input_text}"
        ),
        expected_output="Top 3 operational/security risks and mitigations.",
        agent=ops_auditor,
    )

    crew = Crew(
        agents=[eng_lead, product_lead, ops_auditor],
        tasks=[t_eng, t_product, t_ops],
        process=Process.hierarchical,
        manager_agent=ceo_manager,
        task_callback=_on_task_complete,
        verbose=False,
    )

    def _worker():
        try:
            result = crew.kickoff()
            final_raw = getattr(result, "raw", None) or str(result)
            event_queue.put(("final", final_raw))
        except Exception as exc:
            event_queue.put(("error", exc))
        finally:
            event_queue.put(("done", _DONE))

    threading.Thread(target=_worker, daemon=True).start()

    final_output = ""
    while True:
        try:
            kind, payload = await asyncio.to_thread(event_queue.get, True, 0.25)
        except queue.Empty:
            continue

        if kind == "done":
            break
        elif kind == "error":
            yield AgentEvent(
                step="error",
                node="Hierarchical Crew",
                content=f"CrewAI execution failed: {str(payload)}",
                status="failed",
            ).to_sse()
            return
        elif kind == "task":
            yield AgentEvent(
                step="step_complete",
                node=f"Department Deliverable: {payload['agent']}",
                content=payload["output"],
                data=payload,
            ).to_sse()
        elif kind == "final":
            final_output = str(payload)

    yield AgentEvent(
        step="completed",
        node="CEO Executive Rollup",
        content=final_output or "Hierarchical crew completed.",
        data={"final_output": final_output},
        status="completed",
    ).to_sse()
