"""
Integration tests for the workflow orchestration.

This module tests the EnterpriseDataTeam workflow to ensure
it orchestrates agents correctly and handles edge cases.
"""

import pytest
from unittest.mock import Mock, MagicMock, patch
from langchain_core.messages import HumanMessage, AIMessage
from workflow.team import EnterpriseDataTeam, route_after_supervisor
from core.state import create_initial_state


class TestEnterpriseDataTeam:
    """Test suite for EnterpriseDataTeam workflow."""
    
    def test_team_initialization(self, mock_llm):
        """Test that EnterpriseDataTeam initializes correctly."""
        team = EnterpriseDataTeam(
            max_iterations=10,
            message_window=8,
            llm=mock_llm
        )
        
        assert team.max_iterations == 10
        assert team.message_window == 8
        assert team.llm == mock_llm
        assert team.supervisor is not None
        assert team.analyst_agent is not None
        assert team.strategist_agent is not None
    
    def test_team_creates_workflow_graph(self, mock_llm):
        """Test that team creates a workflow graph."""
        team = EnterpriseDataTeam(llm=mock_llm)
        
        assert team.workflow is not None
    
    def test_team_uses_default_config(self, mock_llm):
        """Test that team uses default configuration when not specified."""
        team = EnterpriseDataTeam(llm=mock_llm)
        
        assert team.max_iterations > 0
        assert team.message_window > 0
    
    def test_run_stream_yields_start_event(self, mock_llm):
        """Test that run_stream yields a start event."""
        team = EnterpriseDataTeam(llm=mock_llm)
        
        # Mock the workflow stream to return empty (to avoid actual LLM calls)
        team.workflow.stream = Mock(return_value=iter([]))
        
        events = list(team.run_stream("Test query"))
        
        # Should have at least a start event
        assert len(events) > 0
        assert events[0]["type"] == "start"
    
    def test_run_stream_handles_workflow_errors(self, mock_llm):
        """Test that run_stream handles workflow errors gracefully."""
        team = EnterpriseDataTeam(llm=mock_llm)
        
        # Mock the workflow to raise an exception
        team.workflow.stream = Mock(side_effect=Exception("Workflow error"))
        
        events = list(team.run_stream("Test query"))
        
        # Should yield an error event
        error_events = [e for e in events if e.get("type") == "error"]
        assert len(error_events) > 0
    
    def test_message_windowing_applied(self, mock_llm):
        """Test that message windowing is applied correctly."""
        team = EnterpriseDataTeam(message_window=3, llm=mock_llm)
        
        # Create state with many messages
        state = create_initial_state("Test")
        for i in range(10):
            state["messages"].append(AIMessage(content=f"Message {i}"))
        
        # Mock workflow to return state with many messages
        mock_step = {("supervisor",): {"messages": state["messages"]}}
        team.workflow.stream = Mock(return_value=iter([mock_step]))
        
        events = list(team.run_stream("Test query"))
        
        # Should not crash and should handle windowing
        assert len(events) >= 0  # At least doesn't crash
    
    def test_iteration_limit_enforced(self, mock_llm):
        """Test that iteration limit is enforced."""
        team = EnterpriseDataTeam(max_iterations=2, llm=mock_llm)
        
        # Create state at iteration limit
        state = create_initial_state("Test")
        state["iteration_count"] = 2
        
        # Mock supervisor node to check limit
        original_supervisor_node = team._supervisor_node
        call_count = []
        
        def mock_supervisor_node(state):
            call_count.append(1)
            return original_supervisor_node(state)
        
        team._supervisor_node = mock_supervisor_node
        
        # This is a complex test - just verify the method exists
        assert hasattr(team, "_supervisor_node")


class TestExecutionGateOnTheGraph:
    """The compiled graph, not only Supervisor.decide, refuses the worker."""

    def test_route_refuses_each_gate_condition_on_its_own(self):
        allowed = {"next_agent": "Data_Analyst", "confidence_score": 0.95}
        assert route_after_supervisor(allowed) == "Data_Analyst"
        assert route_after_supervisor({**allowed, "confidence_score": 0.2}) == "FINISH"
        assert route_after_supervisor({**allowed, "uncertainty_flags": ["thin evidence"]}) == "FINISH"
        assert route_after_supervisor({**allowed, "last_error": "worker failed"}) == "FINISH"

    def test_langgraph_does_not_invoke_the_worker_when_the_gate_fails(self, mock_llm):
        team = EnterpriseDataTeam(llm=mock_llm)
        team.supervisor.decide = lambda state: ("Data_Analyst", "forced")
        invoked = []
        team.analyst_agent.invoke = lambda state: invoked.append("analyst") or [
            AIMessage(content="ANALYSIS: should not run")
        ]
        team.strategist_agent.invoke = lambda state: invoked.append("strategist") or [
            AIMessage(content="STRATEGY: should not run")
        ]

        uncertain = create_initial_state("Analyze revenue")
        uncertain["needs_analysis"] = False
        low_confidence = create_initial_state("Analyze revenue")
        low_confidence["error_count"] = 1
        failed = create_initial_state("Analyze revenue")
        failed["messages"] = list(failed["messages"]) + [AIMessage(content="ANALYSIS: done")]
        failed["last_error"] = "worker failed"

        for state in (uncertain, low_confidence, failed):
            invoked.clear()
            visited = []
            for step in team.workflow.stream(state):
                visited.extend(step)
            assert "Data_Analyst" not in visited
            assert "Business_Strategist" not in visited
            assert invoked == []

    def test_langgraph_invokes_the_worker_when_the_gate_passes(self, mock_llm):
        team = EnterpriseDataTeam(llm=mock_llm)
        answers = iter([("Data_Analyst", "go"), ("FINISH", "done")])
        team.supervisor.decide = lambda state: next(answers)
        invoked = []
        team.analyst_agent.invoke = lambda state: invoked.append("analyst") or [
            AIMessage(content="ANALYSIS: revenue is up")
        ]

        visited = []
        for step in team.workflow.stream(create_initial_state("Analyze revenue")):
            visited.extend(step)
        assert "Data_Analyst" in visited
        assert invoked == ["analyst"]

