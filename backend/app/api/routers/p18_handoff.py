from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p18_handoff import run_handoff

router = APIRouter(prefix="/p18-handoff", tags=["18. Hand-off"])


class HandoffRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Hi! I was charged twice on invoice #INV-9042 ($450.00 each). "
            "Could you verify the invoice and issue a refund credit memo?"
        ),
        description="Customer request to route through Triage -> Billing -> Refunds hand-offs",
    )
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


@router.post("/run")
async def execute_handoff(req: HandoffRequest):
    """
    Run Pattern 18: Hand-off (OpenAI Agents SDK).
    Returns a Server-Sent Events (SSE) stream of peer agent transfers, tool calls, and final answer.
    """
    generator = run_handoff(
        input_text=req.input_text,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
