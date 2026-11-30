from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p13_memory import run_memory

router = APIRouter(prefix="/p13-memory", tags=["13. Memory"])


class MemoryRequest(BaseModel):
    input_text: str = Field(
        default=(
            "I'm planning a team offsite in Tokyo next month with a $12,000 budget and I prefer "
            "vegetarian-friendly venues. Based on my engineering role and tech stack, suggest "
            "2 technical workshop topics and a 2-day agenda."
        ),
        description="Message processed with short-term thread context + long-term store recall/write",
    )
    user_id: str = Field(default="alex_dev", description="Persistent user ID for long-term memory namespace")
    thread_id: str = Field(default="session_1", description="Conversation thread ID for short-term checkpointing")
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


@router.post("/run")
async def execute_memory(req: MemoryRequest):
    """
    Run Pattern 13: Memory (LangGraph Short-Term Checkpoint + Long-Term Store).
    Returns a Server-Sent Events (SSE) stream of memory recall, agent response, and memory writes.
    """
    generator = run_memory(
        input_text=req.input_text,
        user_id=req.user_id,
        thread_id=req.thread_id,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
