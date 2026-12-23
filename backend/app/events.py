"""In-process publish / subscribe for live updates (server-sent events).

The web app runs as one process, so a dictionary of asyncio queues is enough.
Channels:
- "ops"                 the console; event "conversation", data {"id": ...}
- "chat:<conversation>" one customer chat; event "message", data = the message
"""
import asyncio
from collections import defaultdict

_queues: dict[str, set[asyncio.Queue]] = defaultdict(set)


def subscribe(channel: str) -> asyncio.Queue:
    """Start listening. Call unsubscribe() when the client disconnects."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    _queues[channel].add(queue)
    return queue


def unsubscribe(channel: str, queue: asyncio.Queue) -> None:
    _queues[channel].discard(queue)
    if not _queues[channel]:
        del _queues[channel]


def publish(channel: str, event: str, data: dict) -> None:
    """Send to everyone listening on the channel. Never blocks and never raises."""
    for queue in list(_queues.get(channel, ())):
        try:
            queue.put_nowait((event, data))
        except asyncio.QueueFull:
            pass        # a slow client misses an update; the page also polls as a safety net


def message_dict(message) -> dict:
    """The `Message` shape of the HTTP API (docs/contracts.md)."""
    return {"id": str(message.id), "sender": message.sender, "text": message.text,
            "created_at": message.created_at.isoformat()}


def publish_conversation_changed(conversation_id: str, new_messages=()) -> None:
    """Call after committing any change to a conversation."""
    for message in new_messages:
        publish(f"chat:{conversation_id}", "message", message_dict(message))
    publish("ops", "conversation", {"id": conversation_id})
