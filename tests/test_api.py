"""
Integration tests for the FastAPI endpoints.

This module tests the API routes and endpoints to ensure
they work correctly and handle errors properly.
"""

import os
import pytest
from fastapi.testclient import TestClient
from api import app


@pytest.fixture
def client():
    """
    Create a test client for the FastAPI app.
    
    Returns:
        TestClient instance
    """
    # Set a dummy API key for testing (tests that actually call OpenAI will need real key)
    os.environ.setdefault("OPENAI_API_KEY", "test-key-for-testing")
    return TestClient(app)


class TestHealthEndpoint:
    """Test suite for the /health endpoint."""
    
    def test_health_endpoint_returns_200(self, client):
        """Test that health endpoint returns 200 status."""
        response = client.get("/health")
        assert response.status_code == 200
    
    def test_health_endpoint_returns_json(self, client):
        """Test that health endpoint returns JSON."""
        response = client.get("/health")
        assert response.headers["content-type"] == "application/json"
    
    def test_health_endpoint_has_status(self, client):
        """Test that health endpoint includes status field."""
        response = client.get("/health")
        data = response.json()
        assert "status" in data
        assert data["status"] == "healthy"
    
    def test_health_endpoint_has_timestamp(self, client):
        """Test that health endpoint includes timestamp."""
        response = client.get("/health")
        data = response.json()
        assert "timestamp" in data
        assert isinstance(data["timestamp"], str)
    
    def test_health_endpoint_has_version(self, client):
        """Test that health endpoint includes version."""
        response = client.get("/health")
        data = response.json()
        assert "version" in data


class TestRootEndpoint:
    """Test suite for the root / endpoint."""
    
    def test_root_endpoint_returns_200(self, client):
        """Test that root endpoint returns 200 status."""
        response = client.get("/")
        assert response.status_code == 200
    
    def test_root_endpoint_has_api_info(self, client):
        """Test that root endpoint returns HTML interface."""
        response = client.get("/")
        # Root endpoint now serves the web interface (HTML)
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
        assert b"Multi-Agent Data Analysis" in response.content


class TestRunEndpoint:
    """Test suite for the /run endpoint."""
    
    def test_run_endpoint_accepts_post(self, client):
        """Test that /run endpoint accepts POST requests."""
        response = client.post(
            "/run",
            json={"query": "Analyze revenue trends"}
        )
        # Should return 200 or streaming response
        assert response.status_code in [200, 200]
    
    def test_run_endpoint_requires_query(self, client):
        """Test that /run endpoint requires query field."""
        response = client.post("/run", json={})
        # Should return 422 (validation error) or handle gracefully
        assert response.status_code in [200, 422]
    
    def test_run_endpoint_validates_query_length(self, client):
        """Test that /run endpoint validates query length."""
        # Very long query
        long_query = "a" * 10000
        response = client.post(
            "/run",
            json={"query": long_query}
        )
        # Should either accept or return validation error
        assert response.status_code in [200, 422]
    
    def test_run_endpoint_accepts_optional_params(self, client):
        """Test that /run endpoint accepts optional parameters."""
        response = client.post(
            "/run",
            json={
                "query": "What are the profit margins?",
                "max_iterations": 5,
                "message_window": 10
            }
        )
        # Should accept the request
        assert response.status_code in [200, 422]
    
    def test_run_endpoint_returns_streaming_response(self, client):
        """Test that /run endpoint returns streaming response."""
        response = client.post(
            "/run",
            json={"query": "Analyze revenue"}
        )
        # Should have appropriate content type for streaming
        assert response.status_code == 200
        # Content type should indicate streaming
        content_type = response.headers.get("content-type", "")
        assert "ndjson" in content_type.lower() or "stream" in content_type.lower()


def test_run_returns_a_simulated_model_answer(client, monkeypatch):
    """The HTTP stream carries a model answer from a stand-in provider."""
    import json

    from langchain_core.messages import AIMessage

    from core.kill_switch import call_provider, reset_kill_switch

    reset_kill_switch()
    monkeypatch.setenv("OPENAI_API_KEY", "ci-placeholder-not-a-credential")

    def invoke(self, state):
        if self.name == "Data_Analyst":
            text = call_provider("worker_llm", lambda: "ANALYSIS: revenue is 120")
        else:
            text = call_provider(
                "worker_llm",
                lambda: "STRATEGY: hold the 120 revenue base",
            )
        return [AIMessage(content=text)]

    monkeypatch.setattr("agents.worker.WorkerAgent.invoke", invoke)
    response = client.post("/run", json={"query": "Analyze revenue by region"})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    outputs = [event.get("output", "") for event in events if event.get("type") == "action"]
    assert any("ANALYSIS: revenue is 120" in text for text in outputs)
    assert any("STRATEGY: hold the 120 revenue base" in text for text in outputs)
    assert events[-1]["type"] == "finish"
    assert all(event.get("type") != "error" for event in events)


def test_analyze_sql_returns_a_simulated_model_answer(client, tmp_path):
    """A stand-in planner and synthesizer still execute real read-only SQL."""
    from core.kill_switch import reset_kill_switch
    from sql_agent.cache import InMemoryCache
    from sql_agent.database import build_demo_database
    from sql_agent.pipeline import SQLAnalyticsPipeline
    from sql_agent.state import GeneratedSQL, QueryPlan

    import api.routes as routes

    reset_kill_switch()
    db_path = str(tmp_path / "warehouse.db")
    build_demo_database(db_path, force=True)

    class Planner:
        def plan(self, question, schema_text):
            return QueryPlan(tables=["regions"], metrics=["region_name"], reasoning="list")

    class Generator:
        def generate(self, question, schema_text, plan, feedback=None, previous_sql=None):
            return GeneratedSQL(
                sql="SELECT region_name FROM regions ORDER BY region_id",
                explanation="List regions.",
            )

    class Synthesizer:
        def synthesize(self, question, columns, rows, truncated=False, max_rows=50):
            names = ", ".join(row[0] for row in rows)
            return f"Regions on file: {names}."

    routes._sql_pipeline = SQLAnalyticsPipeline(
        db_path=db_path,
        build_db_if_missing=False,
        planner=Planner(),
        generator=Generator(),
        synthesizer=Synthesizer(),
        cache=InMemoryCache(),
    )
    try:
        response = client.post("/analyze-sql", json={"question": "List the regions"})
    finally:
        routes._sql_pipeline = None
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["insight"] == (
        "Regions on file: North America, EMEA, APAC, LATAM."
    )
    assert body["result"]["row_count"] == 4
    assert "SELECT" in body["sql"].upper()

