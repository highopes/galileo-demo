"""
A demo Financial Services Agent using Chainlit and LangGraph, with optional Splunk AO instrumentation.
"""

from typing import Any

import chainlit as cl
from dotenv import load_dotenv
from langchain.schema.runnable.config import RunnableConfig
from langchain_core.callbacks import Callbacks
from langchain_core.messages import AIMessage, HumanMessage

# Load environment variables from .env file
load_dotenv()

from src.splunk_ao_langgraph_fsi_agent.agents.supervisor_agent import create_supervisor_agent  # noqa: E402
from src.splunk_ao_langgraph_fsi_agent.config import get_settings  # noqa: E402
from src.splunk_ao_langgraph_fsi_agent.observability import configure, start_session  # noqa: E402
from src.splunk_ao_langgraph_fsi_agent.prompt_profiles import resolve_supervisor_prompt  # noqa: E402

print(f"Splunk AO instrumentation: {configure()}")


@cl.on_chat_start
async def on_chat_start() -> None:
    """
    Handle the start of a chat session.

    This function is called when a new chat session starts.
    It initializes the chat with a welcome message.
    """
    get_settings()
    prompt_profile, _ = resolve_supervisor_prompt()
    supervisor_agent = create_supervisor_agent(prompt_profile, cl.context.session.id)
    cl.user_session.set("supervisor_agent", supervisor_agent)
    cl.user_session.set("supervisor_prompt_profile", prompt_profile)
    cl.user_session.set("callbacks", start_session(prompt_profile, cl.context.session.id))

    # Send a welcome message to the user
    await cl.Message(content="Welcome to the Brahe Bank assistant! How can I help you today?").send()


@cl.on_message
async def main(msg: cl.Message) -> None:
    """
    Handle the message from the user.

    param message: The message object containing user input.
    """
    supervisor_agent = cl.user_session.get("supervisor_agent")
    if supervisor_agent is None:
        supervisor_agent = create_supervisor_agent(session_id=cl.context.session.id)
        cl.user_session.set("supervisor_agent", supervisor_agent)

    # Create a config using the current Chainlit session ID. This is linked to the memory saver in the graph
    # to allow you to continue the conversation with the same context.
    config: dict[str, Any] = {"configurable": {"thread_id": cl.context.session.id}}

    # Prepare the final answer message to stream the response back to the user
    final_answer = cl.Message(content="")

    # Build the messages dictionary with the user's message
    messages: dict[str, Any] = {"messages": [HumanMessage(content=msg.content)]}

    # Empty unless Splunk AO instrumentation is enabled and its session started
    callbacks: Callbacks = cl.user_session.get("callbacks") or []

    # Set up the config for the streaming response
    runnable_config = RunnableConfig(callbacks=callbacks, **config)

    # Call the graph with the user's message and stream the response back to the user
    async for response_msg in supervisor_agent.astream(input=messages, stream_mode="updates", config=runnable_config):
        # Check for a response from the supervisor agent with the final message
        if supervisor_agent.name in response_msg and "messages" in response_msg[supervisor_agent.name]:
            # Get the last message from the supervisor's response
            message = response_msg[supervisor_agent.name]["messages"][-1]
            # If it is an AI message, then it is the final answer
            if isinstance(message, AIMessage) and message.content:
                await final_answer.stream_token(message.content)  # type: ignore

    # Send the final answer message to the user
    await final_answer.send()


# This is the entry point for running the Chainlit application used for debugging
# Otherwise to run this with hot reload, use `chainlit run app.py -w`
if __name__ == "__main__":
    from chainlit.cli import run_chainlit

    run_chainlit(__file__)
