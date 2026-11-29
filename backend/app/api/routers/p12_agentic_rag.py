from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p12_agentic_rag import run_agentic_rag

router = APIRouter(prefix="/p12-agentic-rag", tags=["12. Agentic RAG"])


class AgenticRAGRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Suppose a SEV-1 incident occurs with suspected PII exposure while our GPU "
            "inference spend hits $13,500 this month. What are ALL the exact notification SLAs, "
            "log retention rules, and FinOps/deployment guardrails we must follow?"
        ),
        description="Multi-hop question requiring iterative vector retrieval and query rewriting",
    )
    top_k: int = Field(default=2, ge=1, le=4, description="Chunks retrieved per search call")
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)


@router.post("/run")
async def execute_agentic_rag(req: AgenticRAGRequest):
    """
    Run Pattern 12: Agentic RAG (LlamaIndex FunctionAgent + VectorStoreIndex).
    Returns a Server-Sent Events (SSE) stream of autonomous search queries, retrieved chunks, and grounded answer.
    """
    generator = run_agentic_rag(
        input_text=req.input_text,
        top_k=req.top_k,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
