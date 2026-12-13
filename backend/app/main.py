from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.app.core.config import settings
from backend.app.api.routers import (
    p01_prompt_chaining,
    p02_routing,
    p03_parallelization,
    p04_orchestrator_workers,
    p05_evaluator_optimizer,
    p06_react,
    p07_plan_and_execute,
    p08_reflection,
    p09_tree_of_thoughts,
    p10_self_consistency,
    p11_tool_use,
    p12_agentic_rag,
    p13_memory,
    p14_hitl,
    p15_guardrails,
    p16_supervisor,
    p17_hierarchical_teams,
    p18_handoff,
)

app = FastAPI(
    title="AI Agent Design Patterns Playground",
    description="Interactive testbed for 20 AI Agent Design Patterns across modern frameworks.",
    version="1.0.0"
)

# CORS configuration for React frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register pattern routers
app.include_router(p01_prompt_chaining.router, prefix="/api")
app.include_router(p02_routing.router, prefix="/api")
app.include_router(p03_parallelization.router, prefix="/api")
app.include_router(p04_orchestrator_workers.router, prefix="/api")
app.include_router(p05_evaluator_optimizer.router, prefix="/api")
app.include_router(p06_react.router, prefix="/api")
app.include_router(p07_plan_and_execute.router, prefix="/api")
app.include_router(p08_reflection.router, prefix="/api")
app.include_router(p09_tree_of_thoughts.router, prefix="/api")
app.include_router(p10_self_consistency.router, prefix="/api")
app.include_router(p11_tool_use.router, prefix="/api")
app.include_router(p12_agentic_rag.router, prefix="/api")
app.include_router(p13_memory.router, prefix="/api")
app.include_router(p14_hitl.router, prefix="/api")
app.include_router(p15_guardrails.router, prefix="/api")
app.include_router(p16_supervisor.router, prefix="/api")
app.include_router(p17_hierarchical_teams.router, prefix="/api")
app.include_router(p18_handoff.router, prefix="/api")

@app.get("/api/health")
async def health_check():
    return {
        "status": "online",
        "default_provider": settings.DEFAULT_PROVIDER,
        "available_keys": {
            "gemini": bool(settings.GEMINI_API_KEY),
            "openai": bool(settings.OPENAI_API_KEY),
            "anthropic": bool(settings.ANTHROPIC_API_KEY),
            "ollama": True,
        },
        "default_models": {
            "gemini": "gemini-3.8-flash",
            "openai": "gpt-4o-mini",
            "anthropic": "claude-3-5-sonnet-latest",
            "ollama": settings.OLLAMA_DEFAULT_MODEL,
        },
        "ollama_base_url": settings.OLLAMA_BASE_URL,
    }

