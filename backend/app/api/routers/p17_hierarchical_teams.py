from fastapi import APIRouter
from pydantic import BaseModel, Field
from typing import Optional
from sse_starlette.sse import EventSourceResponse

from backend.app.patterns.p17_hierarchical_teams import run_hierarchical_teams

router = APIRouter(prefix="/p17-hierarchical-teams", tags=["17. Hierarchical Teams"])


class HierarchicalTeamsRequest(BaseModel):
    input_text: str = Field(
        default=(
            "Launch an enterprise AI Meeting Copilot SaaS product for legal and healthcare "
            "teams with real-time transcription, SOC2/HIPAA compliance, and usage-based billing."
        ),
        description="Enterprise initiative for the CrewAI hierarchical team to plan and roll up",
    )
    target_format: str = Field(default="Executive Brief", description="Format for the CEO rollup")
    provider: Optional[str] = Field(default=None, description="LLM provider: gemini | openai | anthropic | ollama")
    model_name: Optional[str] = Field(default=None, description="Specific model override")
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


@router.post("/run")
async def execute_hierarchical_teams(req: HierarchicalTeamsRequest):
    """
    Run Pattern 17: Hierarchical Teams (CrewAI Process.hierarchical).
    Returns a Server-Sent Events (SSE) stream of department deliverables and CEO rollup.
    """
    generator = run_hierarchical_teams(
        input_text=req.input_text,
        target_format=req.target_format,
        provider=req.provider,
        model_name=req.model_name,
        temperature=req.temperature,
    )
    return EventSourceResponse(generator)
