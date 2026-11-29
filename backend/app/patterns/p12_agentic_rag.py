"""
Pattern 12: Agentic RAG (Autonomous Query Formulation, Retrieval & Multi-Hop Refinement)
Flow: Agent <-> [Query -> VectorStoreIndex -> Retrieved Chunks -> Rewrite & Retry] -> Grounded Answer
Framework: LlamaIndex (FunctionAgent + VectorStoreIndex)
"""

import os
from typing import AsyncGenerator, Dict, List, Optional
from llama_index.core import Document, VectorStoreIndex
from llama_index.core.agent.workflow import FunctionAgent, ToolCall, ToolCallResult
from llama_index.core.tools import FunctionTool

from backend.app.core.config import settings
from backend.app.core.events import AgentEvent


# -------------------------------------------------------------------------
# Sample Enterprise Knowledge Base Documents
# -------------------------------------------------------------------------
_KB_DOCS = [
    Document(
        text=(
            "Document: Engineering Architecture & SLA Policy (v2.4)\n"
            "- Production API uptime SLA is 99.95% measured monthly.\n"
            "- Redis cluster automatic failover must complete in under 15 seconds.\n"
            "- PostgreSQL read-replica replication lag alert threshold is 250ms.\n"
            "- All production deployments must use Blue/Green traffic shifting with automated "
            "canary rollback if 5xx error rate exceeds 0.5% over 3 minutes."
        ),
        metadata={"source": "engineering_sla_policy.md", "domain": "Engineering"},
    ),
    Document(
        text=(
            "Document: Security & Data Governance Handbook (v3.1)\n"
            "- All PII and customer financial records must be encrypted at rest with AES-256-GCM "
            "and in transit with TLS 1.3.\n"
            "- SOC2 Type II audit logs must be retained immutably for 7 years.\n"
            "- Service API keys and OAuth client secrets must be rotated every 90 days.\n"
            "- GDPR Right-to-Erasure deletion requests must be fulfilled within 72 hours across "
            "primary databases and backups."
        ),
        metadata={"source": "security_governance.md", "domain": "Security"},
    ),
    Document(
        text=(
            "Document: FinOps & Cloud Procurement Guidelines (v1.9)\n"
            "- Monthly GPU inference spend is capped at $12,000 unless pre-approved.\n"
            "- Idle A100/H100 inference nodes must auto-scale down after 10 minutes of zero traffic.\n"
            "- Any new SaaS or cloud vendor contract exceeding $5,000/month requires written "
            "sign-off from both VP of Engineering and Finance."
        ),
        metadata={"source": "finops_procurement.md", "domain": "FinOps"},
    ),
    Document(
        text=(
            "Document: Incident Response Runbook (SEV-1 / SEV-2)\n"
            "- SEV-1 (total outage or PII breach): PagerDuty page within 5 minutes, public "
            "status page update within 15 minutes, and blameless post-mortem within 48 hours.\n"
            "- If a SEV-1 involves suspected PII exposure, the Security On-Call must notify "
            "the Data Protection Officer (DPO) within 1 hour and preserve forensic logs.\n"
            "- SEV-2 (degraded performance > 2x p95 latency): Acknowledge within 15 minutes."
        ),
        metadata={"source": "incident_runbook.md", "domain": "Operations"},
    ),
]

# Cache VectorStoreIndex per embedding provider key so repeated runs are fast
_INDEX_CACHE: Dict[str, VectorStoreIndex] = {}


def _get_llamaindex_llm_and_embed(
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.1,
):
    prov = (provider or settings.DEFAULT_PROVIDER).lower()

    if prov == "gemini":
        from llama_index.embeddings.google_genai import GoogleGenAIEmbedding
        from llama_index.llms.google_genai import GoogleGenAI

        api_key = settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        llm = GoogleGenAI(
            model=model_name or "gemini-3.8-flash",
            api_key=api_key,
            temperature=temperature,
        )
        embed = GoogleGenAIEmbedding(api_key=api_key)
        return llm, embed, "gemini"

    elif prov == "openai":
        from llama_index.embeddings.openai import OpenAIEmbedding
        from llama_index.llms.openai import OpenAI

        api_key = settings.OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
        llm = OpenAI(
            model=model_name or "gpt-4o-mini",
            api_key=api_key,
            temperature=temperature,
        )
        embed = OpenAIEmbedding(api_key=api_key)
        return llm, embed, "openai"

    elif prov == "anthropic":
        from llama_index.embeddings.google_genai import GoogleGenAIEmbedding
        from llama_index.llms.anthropic import Anthropic

        api_key = settings.ANTHROPIC_API_KEY or os.getenv("ANTHROPIC_API_KEY")
        gemini_key = settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        llm = Anthropic(
            model=model_name or "claude-3-5-sonnet-latest",
            api_key=api_key,
            temperature=temperature,
        )
        embed = GoogleGenAIEmbedding(api_key=gemini_key)
        return llm, embed, "gemini"

    elif prov == "ollama":
        from llama_index.embeddings.google_genai import GoogleGenAIEmbedding
        from llama_index.llms.ollama import Ollama

        gemini_key = settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        llm = Ollama(
            model=model_name or settings.OLLAMA_DEFAULT_MODEL,
            base_url=settings.OLLAMA_BASE_URL,
            temperature=temperature,
        )
        embed = GoogleGenAIEmbedding(api_key=gemini_key)
        return llm, embed, "gemini"

    raise ValueError(f"Unsupported model provider: '{prov}'")


def _get_or_build_index(embed_model, cache_key: str) -> VectorStoreIndex:
    if cache_key not in _INDEX_CACHE:
        _INDEX_CACHE[cache_key] = VectorStoreIndex.from_documents(
            _KB_DOCS, embed_model=embed_model
        )
    return _INDEX_CACHE[cache_key]


# -------------------------------------------------------------------------
# Streamable Pattern Execution Generator
# -------------------------------------------------------------------------
async def run_agentic_rag(
    input_text: str,
    top_k: int = 2,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    temperature: float = 0.1,
) -> AsyncGenerator[str, None]:
    """
    Executes Pattern 12 (Agentic RAG) using LlamaIndex FunctionAgent + VectorStoreIndex:
    - The agent autonomously formulates vector search queries.
    - Inspects retrieved chunks and scores; if incomplete for multi-hop questions,
      it rewrites/refines its query and retries retrieval before answering.
    """
    yield AgentEvent(
        step="start",
        node="Agentic RAG Setup",
        content=(
            f"Indexing {len(_KB_DOCS)} enterprise policy documents into LlamaIndex `VectorStoreIndex` "
            f"(top_k={top_k}) and initializing `FunctionAgent`..."
        ),
        data={"doc_count": len(_KB_DOCS), "top_k": top_k},
    ).to_sse()

    try:
        llm, embed_model, embed_cache_key = _get_llamaindex_llm_and_embed(
            provider=provider,
            model_name=model_name,
            temperature=temperature,
        )
        index = _get_or_build_index(embed_model, embed_cache_key)
        retriever = index.as_retriever(similarity_top_k=top_k)
    except Exception as e:
        yield AgentEvent(
            step="error",
            node="Agentic RAG Setup",
            content=f"Initialization / indexing failed: {str(e)}",
            status="failed",
        ).to_sse()
        return

    def search_knowledge_base(query: str) -> str:
        """
        Search the enterprise policy vector store for relevant document chunks.
        Call this multiple times with rewritten/focused queries if the first search
        does not cover all parts of a multi-hop question.
        """
        nodes = retriever.retrieve(query)
        if not nodes:
            return "No relevant chunks found. Try rewriting your search query with different keywords."
        formatted: List[str] = []
        for i, n in enumerate(nodes, start=1):
            src = n.metadata.get("source", "unknown")
            score = round(float(n.score or 0.0), 3)
            formatted.append(f"[Chunk {i} | source={src} | score={score}]\n{n.get_content()}")
        return "\n\n".join(formatted)

    rag_tool = FunctionTool.from_defaults(fn=search_knowledge_base)

    agent = FunctionAgent(
        tools=[rag_tool],
        llm=llm,
        system_prompt=(
            "You are an Agentic RAG Research Assistant. You have access to `search_knowledge_base(query)`. "
            "Always retrieve evidence before answering. For multi-part or cross-domain questions "
            "(e.g. spanning Security, Incident Response, SLA, or FinOps), break your retrieval into "
            "focused queries, inspect the retrieved chunks, and rewrite/retry searches until you have "
            "all exact numbers and SLAs. Cite the source document filenames in your final answer."
        ),
    )

    try:
        handler = agent.run(user_msg=input_text)
        async for ev in handler.stream_events():
            if isinstance(ev, ToolCall):
                yield AgentEvent(
                    step="tool_call",
                    node=f"Vector Query ➔ {ev.tool_name}",
                    content=f"Querying VectorStoreIndex with: `{ev.tool_kwargs}`",
                    data={"tool_name": ev.tool_name, "kwargs": ev.tool_kwargs},
                ).to_sse()

            elif isinstance(ev, ToolCallResult):
                yield AgentEvent(
                    step="observation",
                    node=f"Retrieved Chunks ⬅ {ev.tool_name}",
                    content=str(ev.tool_output),
                    data={"tool_name": ev.tool_name},
                ).to_sse()

        result = await handler
        final_output = str(result)

        yield AgentEvent(
            step="completed",
            node="Grounded Answer",
            content=final_output,
            data={"final_output": final_output},
            status="completed",
        ).to_sse()

    except Exception as e:
        yield AgentEvent(
            step="error",
            node="Agentic RAG Loop",
            content=f"Agentic RAG execution failed: {str(e)}",
            status="failed",
        ).to_sse()
