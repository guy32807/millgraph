"""Asks the partner's agent for quotes, over A2A."""

import asyncio

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, new_data_message
from a2a.types import Role, SendMessageRequest, TaskState
from pydantic import ValidationError

from .config import settings
from .types import Quote


class NoAnswer(Exception):
    pass


async def ask_for_quotes(part: str, qty: int, transport: httpx.AsyncBaseTransport | None = None) -> list[Quote]:
    """The transport is for tests, which talk to the partner without a network."""
    headers = {"Authorization": f"Bearer {settings.partner_key}"}
    try:
        async with (
            asyncio.timeout(20),
            httpx.AsyncClient(headers=headers, timeout=10, transport=transport) as http,
        ):
            # The card says where the agent listens and what it speaks. We only had to know its address.
            client = await create_client(settings.partner_url, ClientConfig(httpx_client=http))
            question = new_data_message({"part": part, "qty": qty}, role=Role.ROLE_USER)
            found, state = [], TaskState.TASK_STATE_UNSPECIFIED
            async for update in client.send_message(SendMessageRequest(message=question)):
                if update.HasField("task"):
                    state = update.task.status.state
                elif update.HasField("status_update"):
                    state = update.status_update.status.state
                elif update.HasField("artifact_update"):
                    for data in get_data_parts(update.artifact_update.artifact.parts):
                        found += [Quote.model_validate(q) for q in data["quotes"]]
    except (TimeoutError, httpx.HTTPError, ValidationError, KeyError, TypeError) as e:
        raise NoAnswer(f"The supplier network gave no usable answer ({type(e).__name__}).") from e
    except Exception as e:  # the client library has errors of its own
        raise NoAnswer(f"The supplier network refused ({type(e).__name__}).") from e
    if state != TaskState.TASK_STATE_COMPLETED:
        raise NoAnswer("The supplier network didn't finish.")
    return found
