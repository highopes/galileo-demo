"""
Supervisor Agent for Brahe Bank Application
"""

from langgraph_supervisor import create_supervisor

from .credit_card_information_agent import create_credit_card_information_agent
from .credit_score_agent import create_credit_score_agent
from ..llm import create_chat_model
from ..prompt_profiles import resolve_supervisor_prompt

SUPERVISOR_NAME = "brahe-bank-supervisor-agent"


def create_supervisor_agent(prompt_profile: str | None = None, session_id: str | None = None):
    """
    Create a supervisor agent that manages all the agents in the Brahe Bank application.

    param session_id: The chat session, sent to an AI gateway when APP_MODEL_GATEWAY_HEADERS is true.
    """
    resolved_profile, supervisor_prompt = resolve_supervisor_prompt(prompt_profile)
    bank_supervisor_agent = create_supervisor(
        model=create_chat_model("Supervisor", agent_name=SUPERVISOR_NAME, session_id=session_id),
        agents=[create_credit_card_information_agent(session_id), create_credit_score_agent(session_id)],
        prompt=supervisor_prompt,
        add_handoff_back_messages=True,
        output_mode="full_history",
        supervisor_name=SUPERVISOR_NAME,
    ).compile()
    bank_supervisor_agent.name = SUPERVISOR_NAME

    # Uncomment the following lines to print the compiled graph to the console in Mermaid format
    # print("Compiled Bank Supervisor Agent Graph:")
    # print(bank_supervisor_agent.get_graph().draw_mermaid())

    return bank_supervisor_agent
