"""
FastAPI routes for the Multi-Agent Data Analysis with LangGraph Governance API.

This module defines the REST API endpoints for interacting with the
multi-agent data analysis system.
"""

import hmac
import json
import logging
import asyncio
from datetime import datetime, timezone
from typing import AsyncGenerator, Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse, FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import os

from workflow import EnterpriseDataTeam
from config import (
    AGENT_VERSION,
    CORS_ORIGINS,
    CORS_ALLOW_CREDENTIALS,
    MESSAGE_WINDOW,
    MAX_ITERATIONS_DEFAULT,
)
from core.kill_switch import get_kill_switch
from utils.query_validator import is_query_absurd, is_query_too_ambiguous
from utils.security_guard import is_prompt_injection_attempt

logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(
    title="Multi-Agent Data Analysis with LangGraph Governance",
    description="LangGraph multi-agent data analysis with SQL safety, observability, and governance metadata",
    version="1.0.0",
)

# Configure CORS.
# NOTE: A wildcard origin ("*") cannot be combined with credentials - browsers
# reject it and it is a security risk. CORS_ALLOW_CREDENTIALS is derived from
# the configured origins so we never ship that unsafe combination.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=CORS_ALLOW_CREDENTIALS,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================================
# REQUEST/RESPONSE MODELS
# ============================================================================

class QueryRequest(BaseModel):
    """Request model for workflow execution."""
    query: str = Field(
        ...,
        description="User query to process through the multi-agent system",
        min_length=1,
        max_length=5000
    )
    max_iterations: int = Field(
        default=MAX_ITERATIONS_DEFAULT,
        description="Maximum number of workflow iterations",
        ge=1,
        le=50
    )
    message_window: int = Field(
        default=MESSAGE_WINDOW,
        description="Number of messages to keep in conversation history",
        ge=1,
        le=50
    )


class SQLAnalyzeRequest(BaseModel):
    """Request model for the SQL analytics pipeline."""
    question: str = Field(
        ...,
        description="Natural-language analytics question to answer with SQL",
        min_length=1,
        max_length=5000,
    )
    session_id: str = Field(
        default="",
        description="Optional session identifier surfaced in LangSmith traces",
        max_length=128,
    )


class KillSwitchCommand(BaseModel):
    """Operator note. The bearer token authorizes the change, not this body.

    ``actor`` is accepted and ignored. It is not a verified identity.
    """

    reason: str = Field(min_length=1, max_length=200)
    actor: str = Field(default="", max_length=64)


class HealthResponse(BaseModel):
    """Health check response model."""
    status: str
    timestamp: str
    version: str


# The SQL pipeline is expensive to construct (builds agents + demo DB), so it is
# created once on first use and reused across requests.
_sql_pipeline = None
_sql_pipeline_lock = asyncio.Lock()


async def _get_sql_pipeline():
    global _sql_pipeline
    if _sql_pipeline is None:
        async with _sql_pipeline_lock:
            if _sql_pipeline is None:
                from sql_agent import get_pipeline

                _sql_pipeline = await asyncio.to_thread(get_pipeline)
    return _sql_pipeline


# ============================================================================
# API ROUTES
# ============================================================================

def _bearer(value: Optional[str]) -> str:
    if value and value.startswith("Bearer "):
        return value[7:]
    return ""


def _require_emergency(authorization: Optional[str]) -> None:
    """Shared-secret check for engage and status.

    Unset ``KILL_SWITCH_TOKEN`` refuses every control-plane read and engage.
    This is not role-based authorization and not a revocation service.
    Emergency engage uses this token alone so a halt is not delayed.
    """
    expected = os.getenv("KILL_SWITCH_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Kill switch control is not configured.",
        )
    presented = _bearer(authorization)
    if not presented or not hmac.compare_digest(presented, expected):
        raise HTTPException(status_code=401, detail="Emergency token required.")


def _require_recovery(authorization: Optional[str], release_authorization: Optional[str]) -> None:
    """Two-token operational recovery.

    Needs the emergency token and a second recovery token. These are shared
    secrets. They are not Dual-Key Controlled Recovery: there is no verified
    person, no duty separation, no incident binding, no expiry, and no replay nonce.
    """
    _require_emergency(authorization)
    expected = os.getenv("KILL_SWITCH_RELEASE_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Recovery key is not configured.",
        )
    presented = _bearer(release_authorization)
    if not presented or not hmac.compare_digest(presented, expected):
        raise HTTPException(status_code=401, detail="Recovery token required.")


def _switch_call(action):
    try:
        return action()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _halt_if_engaged(surface: str) -> None:
    if get_kill_switch().refuse_if_engaged(surface):
        raise HTTPException(
            status_code=503,
            detail="Kill switch engaged. Execution is halted.",
        )


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """
    Health check endpoint.
    
    Returns:
        Health status and server information
    """
    return HealthResponse(
        status="healthy",
        timestamp=datetime.now(timezone.utc).isoformat(),
        version=AGENT_VERSION,
    )


@app.post("/run")
async def run_workflow(request: QueryRequest):
    """
    Execute the multi-agent workflow and stream results.
    
    This endpoint processes a user query through the supervisor-worker
    multi-agent system and streams events as they occur. Events are
    returned as NDJSON (newline-delimited JSON) for easy parsing.
    
    Args:
        request: QueryRequest containing the user query and optional parameters
        
    Returns:
        StreamingResponse with NDJSON events
        
    Example:
        POST /run
        {
            "query": "Analyze the revenue trends for Q1 and Q2",
            "max_iterations": 10,
            "message_window": 8
        }
    """
    try:
        _halt_if_engaged("http_run")
        # Validate query before processing
        is_absurd, absurd_reason = is_query_absurd(request.query)
        if is_absurd:
            logger.warning(f"Rejected absurd query: {request.query[:50]}... Reason: {absurd_reason}")
            raise HTTPException(
                status_code=400,
                detail=f"Query rejected: {absurd_reason}. Please provide a valid data analysis question."
            )
        blocked, block_reason = is_prompt_injection_attempt(request.query)
        if blocked:
            logger.warning("Rejected prompt-injection pattern in /run query")
            raise HTTPException(status_code=400, detail=f"Query rejected: {block_reason}.")
        
        # Check if query is too ambiguous (warn but allow)
        is_ambiguous, ambiguity_suggestion = is_query_too_ambiguous(request.query)
        if is_ambiguous:
            logger.info(f"Ambiguous query detected: {request.query}. Suggestion: {ambiguity_suggestion}")
            # Don't reject, but log for monitoring
        
        # Initialize the agent team with custom parameters
        agent_team = EnterpriseDataTeam(
            max_iterations=request.max_iterations,
            message_window=request.message_window
        )
        
        # Create async generator for streaming
        # This wraps the synchronous workflow stream into an async generator
        # that can be consumed by FastAPI's StreamingResponse
        async def event_generator() -> AsyncGenerator[str, None]:
            """
            Async generator that wraps the synchronous workflow stream.
            
            Converts synchronous workflow events into async NDJSON stream
            for real-time client updates.
            
            Yields:
                JSON-encoded event strings (NDJSON format - newline-delimited JSON)
            """
            try:
                # Stream workflow events from the multi-agent team
                # Each event represents a step in the workflow (decision, action, etc.)
                for event in agent_team.run_stream(request.query):
                    # Small delay for better UX (prevents overwhelming the client)
                    # Also allows for smoother streaming experience
                    await asyncio.sleep(0.1)
                    
                    # Serialize event to JSON
                    try:
                        event_json = json.dumps(event, default=str)
                        yield event_json + "\n"
                    except Exception as e:
                        logger.exception("Event serialization failed")
                        error_event = {
                            "type": "error",
                            "time": datetime.now(timezone.utc).isoformat(),
                            "error": f"Event serialization failed: {str(e)}"
                        }
                        yield json.dumps(error_event) + "\n"
                        
            except asyncio.CancelledError:
                logger.info("Client disconnected during streaming")
                return
            except Exception as e:
                logger.exception("Streaming generator failed")
                error_event = {
                    "type": "error",
                    "time": datetime.now(timezone.utc).isoformat(),
                    "error": f"Server streaming error: {str(e)}"
                }
                yield json.dumps(error_event) + "\n"
        
        # Return streaming response
        return StreamingResponse(
            event_generator(),
            media_type="application/x-ndjson",
            headers={
                "X-Accel-Buffering": "no",  # Disable nginx buffering
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            }
        )
    
    except HTTPException:
        # Deliberate HTTP errors (e.g. 400 for absurd queries) must propagate
        # unchanged - otherwise the broad handler below would mask them as 500s.
        raise
    except Exception as e:
        logger.exception("Workflow execution failed")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to execute workflow: {str(e)}"
        )


@app.post("/analyze-sql")
async def analyze_sql(request: SQLAnalyzeRequest):
    """
    Answer a natural-language question through the SQL analytics pipeline.

    The question is planned, translated to SQL, safety-checked and validated
    against the schema registry, executed read-only against the demo warehouse,
    and the rows are synthesized into a grounded business insight. The pipeline
    self-corrects on validation/execution failures (bounded retries).

    Args:
        request: SQLAnalyzeRequest with the question and optional session id.

    Returns:
        JSON with the final insight, the executed SQL, the result set,
        validation details, retry count, and the per-stage audit trail.
    """
    try:
        _halt_if_engaged("http_sql")
        is_absurd, absurd_reason = is_query_absurd(request.question)
        if is_absurd:
            raise HTTPException(
                status_code=400,
                detail=f"Question rejected: {absurd_reason}.",
            )
        blocked, block_reason = is_prompt_injection_attempt(request.question)
        if blocked:
            raise HTTPException(
                status_code=400,
                detail=f"Question rejected: {block_reason}.",
            )

        pipeline = await _get_sql_pipeline()
        state = await asyncio.to_thread(
            pipeline.run, request.question, session_id=request.session_id or None
        )
        return {
            "question": request.question,
            "status": state.get("status"),
            "insight": state.get("insight"),
            "sql": state.get("sql"),
            "explanation": state.get("sql_explanation"),
            "validation": state.get("validation"),
            "result": state.get("result"),
            "attempts": state.get("attempts"),
            "cache_hit": state.get("cache_hit"),
            "history": state.get("history"),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("SQL pipeline execution failed")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to execute SQL pipeline: {str(e)}",
        )


@app.get("/ops/kill-switch")
async def kill_switch_status(authorization: Optional[str] = Header(default=None)) -> dict:
    """Return halt state. Requires the emergency token. Does not echo the token."""
    _require_emergency(authorization)
    return get_kill_switch().status()


@app.post("/ops/kill-switch/engage")
async def kill_switch_engage(
    command: KillSwitchCommand,
    authorization: Optional[str] = Header(default=None),
) -> dict:
    """Halt execution. One emergency token is enough; recovery is not required."""
    _require_emergency(authorization)
    return _switch_call(
        lambda: get_kill_switch().engage(principal="emergency", reason=command.reason)
    )


@app.post("/ops/kill-switch/release")
async def kill_switch_release(
    command: KillSwitchCommand,
    authorization: Optional[str] = Header(default=None),
    x_release_authorization: Optional[str] = Header(default=None),
) -> dict:
    """Two-token operational recovery. Requires both tokens. This is not Dual-Key."""
    _require_recovery(authorization, x_release_authorization)
    return _switch_call(
        lambda: get_kill_switch().release(principal="recovery", reason=command.reason)
    )


# Mount static files for the web interface
# Get the project root directory (parent of api directory)
_api_file_path = os.path.abspath(__file__)
_api_dir = os.path.dirname(_api_file_path)
_project_root = os.path.dirname(_api_dir)
static_dir = os.path.join(_project_root, "static")

# Normalize the path to handle any path issues
static_dir = os.path.normpath(static_dir)

# Store static_dir for use in routes
STATIC_DIR = static_dir

# Mount static files if directory exists
if os.path.exists(static_dir):
    # Mount CSS and JS files
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    logger.info(f"Static files mounted from: {static_dir}")
else:
    logger.warning(f"Static directory not found at: {static_dir}")


@app.get("/", response_class=HTMLResponse)
async def root():
    """
    Root endpoint - serves the web interface.
    
    Returns:
        HTML file for the web interface
    """
    index_path = os.path.join(STATIC_DIR, "index.html")
    
    # Debug logging
    logger.info(f"Root endpoint called")
    logger.info(f"Looking for index.html at: {index_path}")
    logger.info(f"File exists: {os.path.exists(index_path)}")
    
    if os.path.exists(index_path):
        try:
            # Read the HTML file and return it
            with open(index_path, 'r', encoding='utf-8') as f:
                html_content = f.read()
            logger.info(f"Successfully loaded index.html ({len(html_content)} bytes)")
            return HTMLResponse(content=html_content)
        except Exception as e:
            logger.error(f"Error reading index.html: {e}")
            return HTMLResponse(
                content=f"<h1>Error loading interface</h1><p>{str(e)}</p>",
                status_code=500
            )
    else:
        # Fallback to API info if static files not found
        logger.error(f"index.html not found at: {index_path}")
        logger.error(f"Static directory: {STATIC_DIR}")
        logger.error(f"Project root: {_project_root}")
        # Return HTML with error message
        error_html = f"""
        <!DOCTYPE html>
        <html>
        <head><title>Interface Not Found</title></head>
        <body>
            <h1>Web Interface Not Found</h1>
            <p>Expected path: {index_path}</p>
            <p>Static directory: {STATIC_DIR}</p>
            <p>Please ensure static/index.html exists.</p>
        </body>
        </html>
        """
        return HTMLResponse(content=error_html, status_code=404)

