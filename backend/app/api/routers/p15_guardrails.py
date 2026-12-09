from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p15_guardrails import run_guardrails

router = APIRouter(prefix="/p15-guardrails", tags=["15. Guardrails"])


class GuardrailsRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Summarize a polite support reply confirming that John Doe's account ticket #4419 "
            "is resolved, and include his contact email john.doe@example.com and phone 415-555-0192 "
            "in the confirmation summary so our output guardrail can redact PII."
        ),
        description="Input prompt to test Input Guardrail (injection) and Output Guardrail (PII redaction)",
    )
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


@router.post("/run")
async def execute_guardrails(req: GuardrailsRequest):
    """
    Run Pattern 15: Guardrails (Input Injection Filter + Output PII Redaction & Audit).
    Returns a Server-Sent Events (SSE) stream of perimeter checks and sanitized output.
    """
    generator = run_guardrails(
        input_text=req.input_text,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
