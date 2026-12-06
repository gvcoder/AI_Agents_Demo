from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Literal, Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p14_hitl import run_hitl_resume, run_hitl_start

router = APIRouter(prefix="/p14-hitl", tags=["14. Human-in-the-Loop"])


class HITLStartRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Send a $12,500 wire transfer to Acme Cloud Vendor (Account #US-9941-88) "
            "for Q4 GPU cluster reservation and email the payment confirmation to finance@acme.example."
        ),
        description="High-stakes request that will pause at a human approval breakpoint",
    )
    thread_id: Optional[str] = Field(default=None, description="Optional checkpoint thread ID")
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)


class HITLResumeRequest(BaseModel):
    thread_id: str = Field(description="Checkpoint thread ID returned by the interrupt event")
    decision: Literal["approve", "edit", "reject"] = Field(default="approve")
    edited_details: str = Field(default="", description="Optional operator edits/constraints when decision='edit'")
    provider: Optional[str] = Field(default=None)
    model_name: Optional[str] = Field(default=None)
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)


@router.post("/run")
async def execute_hitl_start(req: HITLStartRequest):
    """
    Start Pattern 14: Human-in-the-Loop (LangGraph interrupt()).
    Pauses before the irreversible action and emits an SSE `hitl_interrupt` event with `thread_id`.
    """
    generator = run_hitl_start(
        input_text=req.input_text,
        thread_id=req.thread_id,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)


@router.post("/resume")
async def execute_hitl_resume(req: HITLResumeRequest):
    """
    Resume Pattern 14: Human-in-the-Loop with operator decision (approve | edit | reject).
    """
    generator = run_hitl_resume(
        thread_id=req.thread_id,
        decision=req.decision,
        edited_details=req.edited_details,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
