"""Deliver optional webhook notifications when a plug switches state."""

import asyncio
import http.client
import json
import logging
from datetime import UTC, datetime
from urllib.parse import SplitResult

from .models import PlugStatus

logger = logging.getLogger(__name__)


class WebhookNotifier:
    def __init__(self, destination: SplitResult) -> None:
        self._destination = destination
        self._states: dict[str, bool] = {}
        self._queue: asyncio.Queue[dict[str, str | bool]] = asyncio.Queue(maxsize=64)

    def observe(self, status: PlugStatus) -> None:
        if not status.connection_ok:
            return
        previous = self._states.get(status.plug_id)
        self._states[status.plug_id] = status.is_on
        if previous is None or previous == status.is_on:
            return
        try:
            self._queue.put_nowait(
                {
                    "event": "plug_state_changed",
                    "plug_id": status.plug_id,
                    "name": status.name,
                    "is_on": status.is_on,
                    "timestamp": datetime.now(UTC).isoformat(),
                }
            )
        except asyncio.QueueFull:
            logger.warning("Webhook queue is full", extra={"plug_id": status.plug_id})

    async def run(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                await asyncio.to_thread(self._deliver, event)
            except (http.client.HTTPException, OSError, ValueError) as error:
                logger.warning(
                    "Webhook delivery failed (%s)",
                    type(error).__name__,
                    extra={
                        "plug_id": event["plug_id"],
                        "error_type": type(error).__name__,
                    },
                )

    def _deliver(self, event: dict[str, str | bool]) -> None:
        url = self._destination
        connection_class = (
            http.client.HTTPSConnection
            if url.scheme == "https"
            else http.client.HTTPConnection
        )
        target = url.path or "/"
        if url.query:
            target += "?" + url.query
        connection = connection_class(url.hostname or "", port=url.port, timeout=3)
        try:
            connection.request(
                "POST", target, json.dumps(event), {"Content-Type": "application/json"}
            )
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise http.client.HTTPException("Webhook rejected the notification")
        finally:
            connection.close()
