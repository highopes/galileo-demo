"""
A credit score agent for the Brahe Bank application.
"""

from langgraph.graph.graph import CompiledGraph
from langgraph.prebuilt import create_react_agent

from ..llm import create_chat_model
from ..tools.credit_score_tool import CreditScoreTool


def create_credit_score_agent(session_id: str | None = None) -> CompiledGraph:
    """
    Create an agent that can help with inquires about your credit score.

    param session_id: The chat session, sent to an AI gateway when APP_MODEL_GATEWAY_HEADERS is true.
    returns: A compiled graph for this agent.
    """

    # Create an agent
    agent = create_react_agent(
        model=create_chat_model("Credit Score Agent", agent_name="credit-score-agent", session_id=session_id),
        tools=[CreditScoreTool()],
        prompt=(
            """
            You are an expert on credit score. Provide the user with their credit score from the credit_score_tool.
            """
        ),
        name="credit-score-agent",
    )

    # Uncomment the following lines to print the compiled graph to the console in Mermaid format
    # print("Compiled Credit Score Agent Graph:")
    # print(agent.get_graph().draw_mermaid())

    # Return the compiled graph
    return agent
