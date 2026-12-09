from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p16_supervisor import run_supervisor

router = APIRouter(prefix="/p16-supervisor", tags=["16. Supervisor"])


class SupervisorRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Design and implement a lightweight webhook signature verification service in Python "
            "using HMAC-SHA256 with replay-attack protection (timestamp window), including "
            "architecture trade-offs, FastAPI middleware code, and developer integration docs."
        ),
        description="Multidisciplinary task for the Supervisor to delegate across Researcher, Coder, and Writer",
    )
    target_format: str = Field(default="Executive Brief", description="Format for the final synthesized deliverable")
    max_turns: int = Field(default=5, ge=2, le=8, description="Maximum specialist delegations")
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


@router.post("/run")
async def execute_supervisor(req: SupervisorRequest):
    """
    Run Pattern 16: Supervisor (LangGraph Multi-Agent Coordinator).
    Returns a Server-Sent Events (SSE) stream of supervisor delegations, specialist outputs, and final synthesis.
    """
    generator = run_supervisor(
        input_text=req.input_text,
        target_format=req.target_format,
        max_turns=req.max_turns,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
