"""
Multi-agent team workflow implementation.

This module contains the EnterpriseDataTeam class that orchestrates the
supervisor-worker pattern using LangGraph.
"""

import logging
from typing import Generator, Optional
from datetime import datetime, timezone
from langchain_openai import ChatOpenAI
from langchain_core.messages import BaseMessage, AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.graph import StateGraph, END

from core.decision_engine import route_after_supervisor
from core.kill_switch import bind_run_epoch
from core.state import AgentState, create_initial_state, merge_partial_state
from core.state_signals import refresh_control_signals
from agents import DataAnalystAgent, BusinessStrategistAgent, SupervisorAgent
from utils.observability import build_run_config, tracing_enabled
from config import (
    MAX_ITERATIONS_DEFAULT,
    MESSAGE_WINDOW,
    VALID_AGENTS,
    DEFAULT_MODEL,
    LLM_TEMPERATURE,
)

logger = logging.getLogger(__name__)


class EnterpriseDataTeam:
    """
    Enterprise multi-agent data analysis team.
    
    This class orchestrates a supervisor-worker pattern where:
    - Supervisor: Routes tasks to appropriate workers
    - Data_Analyst: Performs data analysis tasks
    - Business_Strategist: Provides strategic recommendations based on analysis
    
    The workflow uses LangGraph to manage state and control flow.
    """
    
    def __init__(
        self,
        max_iterations: int = MAX_ITERATIONS_DEFAULT,
        message_window: int = MESSAGE_WINDOW,
        llm: Optional[ChatOpenAI] = None
    ):
        """
        Initialize the multi-agent team.
        
        Args:
            max_iterations: Maximum number of workflow iterations before forcing termination
            message_window: Number of messages to keep in conversation history
            llm: Optional shared LLM instance (creates new one if not provided)
        """
        self.max_iterations = max_iterations
        self.message_window = message_window
        
        # Initialize shared LLM if not provided
        # Using a shared LLM instance ensures consistent behavior and reduces initialization overhead
        if llm is None:
            self.llm = ChatOpenAI(
                model=DEFAULT_MODEL,
                temperature=LLM_TEMPERATURE
            )
        else:
            self.llm = llm
        
        # Initialize agents with shared LLM instance
        # This allows all agents to use the same model configuration
        self.supervisor = SupervisorAgent(
            llm=self.llm,
            max_iterations=max_iterations,
        )
        self.analyst_agent = DataAnalystAgent(llm=self.llm)
        self.strategist_agent = BusinessStrategistAgent(llm=self.llm)
        
        # Build and compile the workflow graph
        # The graph defines the flow: supervisor -> workers -> supervisor -> (finish or continue)
        self.workflow = self._build_graph()
    
    def _build_graph(self) -> StateGraph:
        """
        Build the LangGraph workflow graph.
        
        The graph structure:
        - Entry point: supervisor
        - Nodes: supervisor, Data_Analyst, Business_Strategist
        - Edges: Workers return to supervisor, supervisor routes conditionally
        
        Returns:
            Compiled LangGraph workflow
        """
        graph = StateGraph(AgentState)
        
        # Add nodes. Each node is wrapped in a RunnableLambda carrying its own
        # LangSmith run_name and tag so individual agent steps are filterable in
        # the dashboard (e.g. filter by "data_analyst"). This is additive
        # instrumentation only - the wrapped functions are unchanged and behave
        # identically whether or not tracing is enabled.
        graph.add_node(
            "supervisor",
            RunnableLambda(self._supervisor_node).with_config(
                run_name="supervisor", tags=["supervisor"]
            ),
        )
        graph.add_node(
            "Data_Analyst",
            RunnableLambda(self._analyst_node).with_config(
                run_name="data_analyst", tags=["data_analyst"]
            ),
        )
        graph.add_node(
            "Business_Strategist",
            RunnableLambda(self._strategist_node).with_config(
                run_name="business_strategist", tags=["business_strategist"]
            ),
        )
        
        # Set entry point
        graph.set_entry_point("supervisor")
        
        # Workers always return to supervisor
        graph.add_edge("Data_Analyst", "supervisor")
        graph.add_edge("Business_Strategist", "supervisor")
        
        # This function, not the stored next_agent string, decides whether
        # LangGraph is allowed to enter a worker.
        graph.add_conditional_edges(
            "supervisor",
            route_after_supervisor,
            {
                "Data_Analyst": "Data_Analyst",
                "Business_Strategist": "Business_Strategist",
                "FINISH": END
            }
        )
        
        return graph.compile()
    
    def _analyst_node(self, state: AgentState) -> dict:
        """
        Execute the Data_Analyst worker node.
        
        This node:
        1. Invokes the Data_Analyst agent
        2. Extracts structured data from analysis results
        3. Stores the raw data in state for the Business_Strategist to use
        
        Args:
            state: Current workflow state
            
        Returns:
            Partial state update with analyst's response and raw_data
        """
        try:
            # Invoke agent - returns list of messages (agent response + tool responses)
            result_messages = self.analyst_agent.invoke(state)
            
            # Ensure we have a list
            if not isinstance(result_messages, list):
                result_messages = [result_messages] if isinstance(result_messages, BaseMessage) else [AIMessage(content=str(result_messages))]
            
            # Extract structured data from analysis results for Business_Strategist
            raw_data = None
            import json
            import re
            
            # Look for "DATA: {...}" in the result messages
            for msg in result_messages:
                if hasattr(msg, 'content'):
                    content = msg.content
                    # Try to extract structured data from "DATA: {...}" section
                    data_match = re.search(r'DATA:\s*(\{.*?\})', content, re.DOTALL)
                    if data_match:
                        try:
                            raw_data = json.loads(data_match.group(1))
                            logger.info(f"Extracted raw_data from analysis: {raw_data}")
                            break
                        except json.JSONDecodeError:
                            pass
            
            new_messages = state["messages"] + result_messages
            partial = refresh_control_signals({**state, "messages": new_messages})
            return {
                "messages": new_messages,
                "iteration_count": state["iteration_count"] + 1,
                "next_agent": None,
                "last_error": None,
                "raw_data": raw_data,
                "last_agent": "Data_Analyst",
                **{k: partial[k] for k in (
                    "has_analysis", "has_strategy", "needs_analysis",
                    "needs_strategy", "confidence_score", "error_count",
                ) if k in partial},
            }
            
        except Exception as e:
            logger.exception("Data_Analyst node failed")
            error_msg = AIMessage(content=f"ERROR: Data_Analyst failed: {str(e)}")
            return {
                "messages": state["messages"] + [error_msg],
                "iteration_count": state["iteration_count"] + 1,
                "next_agent": None,
                "last_error": str(e),
                "raw_data": state.get("raw_data"),
                "last_agent": "Data_Analyst",
                "error_count": state.get("error_count", 0) + 1,
            }
    
    def _strategist_node(self, state: AgentState) -> dict:
        """
        Execute the Business Strategist worker node.
        
        Args:
            state: Current workflow state
            
        Returns:
            Partial state update with strategist's response
        """
        try:
            # Invoke agent - returns list of messages (agent response)
            result_messages = self.strategist_agent.invoke(state)
            
            # Ensure we have a list
            if not isinstance(result_messages, list):
                result_messages = [result_messages] if isinstance(result_messages, BaseMessage) else [AIMessage(content=str(result_messages))]
            
            new_messages = state["messages"] + result_messages
            partial = refresh_control_signals({**state, "messages": new_messages})
            return {
                "messages": new_messages,
                "iteration_count": state["iteration_count"] + 1,
                "next_agent": None,
                "last_error": None,
                "last_agent": "Business_Strategist",
                **{k: partial[k] for k in (
                    "has_analysis", "has_strategy", "needs_analysis",
                    "needs_strategy", "confidence_score",
                ) if k in partial},
            }

        except Exception as e:
            logger.exception("Business_Strategist node failed")
            error_msg = AIMessage(content=f"ERROR: Business_Strategist failed: {str(e)}")
            return {
                "messages": state["messages"] + [error_msg],
                "iteration_count": state["iteration_count"] + 1,
                "next_agent": None,
                "last_error": str(e),
                "last_agent": "Business_Strategist",
                "error_count": state.get("error_count", 0) + 1,
            }
    
    def _supervisor_node(self, state: AgentState) -> dict:
        """
        Execute the supervisor routing node.
        
        This node:
        1. Checks iteration limits
        2. Detects completion conditions (analysis + strategy done)
        3. Detects infinite loops (same agent called repeatedly)
        4. Calls supervisor to make routing decision
        5. Validates the decision
        6. Updates state with routing information
        
        Args:
            state: Current workflow state
            
        Returns:
            Partial state update with routing decision
        """
        signals = refresh_control_signals(state)
        try:
            next_agent, reasoning = self.supervisor.decide(state)
        except Exception as e:
            logger.exception("Supervisor decision failed")
            return {
                "next_agent": "FINISH",
                "reasoning": f"Supervisor error: {str(e)}",
                "last_error": f"Supervisor failure: {str(e)}",
                **signals,
            }

        if next_agent not in VALID_AGENTS:
            logger.warning(f"Invalid agent from supervisor: {next_agent}")
            return {
                "next_agent": "FINISH",
                "reasoning": f"Invalid routing '{next_agent}'. Forcing termination.",
                "last_error": f"Invalid routing: {next_agent}",
                **signals,
            }

        supervisor_msg = AIMessage(
            content=f"[Supervisor] Routing to {next_agent}. Reasoning: {reasoning}"
        )

        return {
            "next_agent": next_agent,
            "reasoning": reasoning,
            "messages": state["messages"] + [supervisor_msg],
            "last_agent": "Supervisor",
            **signals,
        }
    
    def run_stream(
        self, query: str, session_id: Optional[str] = None
    ) -> Generator[dict, None, None]:
        """
        Execute the workflow and stream events as they occur.
        
        This method runs the workflow and yields structured events that can be
        consumed by a frontend or API. Events include:
        - start: Workflow initialization
        - decision: Supervisor routing decisions
        - action: Worker agent outputs
        - finish: Workflow completion
        - error: Error events
        
        Args:
            query: Initial user query to process
            session_id: Optional session identifier propagated into LangSmith
                metadata for run correlation (a UUID is generated if omitted)
            
        Yields:
            Dictionary events with type, timestamp, and relevant data
        """
        # Initialize state
        state = create_initial_state(query)
        
        # Build the LangSmith run configuration (run name, filterable tags, and
        # governance metadata). It is always passed to the graph; when tracing
        # is disabled LangChain simply ignores it, so this is side-effect free.
        run_config = build_run_config(query, session_id=session_id)
        if tracing_enabled():
            logger.info(
                "LangSmith tracing enabled - run_name=%s",
                run_config.get("run_name"),
            )
        
        # Yield start event
        yield {
            "type": "start",
            "time": datetime.now(timezone.utc).isoformat(),
            "data": f"Workflow started: {query}",
        }
        
        try:
            with bind_run_epoch():
                yield from self._stream_steps(state, run_config)
        except Exception as e:
            logger.exception("Unexpected error during workflow streaming")
            yield {
                "type": "error",
                "time": datetime.now(timezone.utc).isoformat(),
                "error": f"Workflow runtime error: {str(e)}",
            }

    def _stream_steps(self, state, run_config):
        """Yield workflow events while ``run_epoch`` stays bound."""
        try:
            # Stream workflow execution
            for step in self.workflow.stream(state, config=run_config):
                # Step is a dict: {node_name: partial_state}
                for node_name, partial in step.items():
                    # Merge partial state update
                    state = merge_partial_state(state, partial)
                    
                    # Apply message windowing to prevent token overflow
                    # This keeps only the most recent N messages, discarding older context
                    # This is critical for long-running conversations to stay within token limits
                    if len(state["messages"]) > self.message_window:
                        # Keep only the most recent messages (sliding window approach)
                        state["messages"] = state["messages"][-self.message_window:]
                    
                    # Yield appropriate event based on node
                    if node_name == "supervisor":
                        yield {
                            "type": "decision",
                            "time": datetime.now(timezone.utc).isoformat(),
                            "agent": "Supervisor",
                            "decision": state.get("next_agent"),
                            "reasoning": state.get("reasoning"),
                            "iteration_count": state["iteration_count"],
                            "last_error": state.get("last_error"),
                        }
                    else:
                        # Worker node output
                        last_msg = (
                            state["messages"][-1].content
                            if state["messages"]
                            else ""
                        )
                        yield {
                            "type": "action",
                            "time": datetime.now(timezone.utc).isoformat(),
                            "agent": node_name,
                            "output": last_msg,
                            "iteration_count": state["iteration_count"],
                            "last_error": state.get("last_error"),
                        }
            
            # Yield completion event
            yield {
                "type": "finish",
                "time": datetime.now(timezone.utc).isoformat(),
                "data": "Workflow completed successfully",
                "final_iteration_count": state["iteration_count"],
            }
            
        except Exception as e:
            logger.exception("Unexpected error during workflow streaming")
            yield {
                "type": "error",
                "time": datetime.now(timezone.utc).isoformat(),
                "error": f"Workflow runtime error: {str(e)}",
            }

