"""Execute the configured on/off schedules in their local time zone."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .models import Schedule
from .smart_plug_manager import PlugControlError, SmartPlugManager

logger = logging.getLogger(__name__)


class PlugScheduler:
    def __init__(
        self, manager: SmartPlugManager, rules: Sequence[Schedule], timezone: str
    ) -> None:
        self.manager = manager
        self.rules = rules
        self.zone = ZoneInfo(timezone)
        self._date: date | None = None
        self._completed: set[Schedule] = set()

    async def run(self) -> None:
        while True:
            now = datetime.now(UTC)
            await self.run_due(now)
            elapsed = (datetime.now(UTC) - now).total_seconds()
            await asyncio.sleep(
                max(0.1, 60 - now.second - now.microsecond / 1e6 - elapsed)
            )

    async def run_due(self, now: datetime) -> None:
        local = now.astimezone(self.zone)
        if self._date != local.date():
            self._date = local.date()
            self._completed.clear()
        minute = local.time().replace(second=0, microsecond=0)
        due = [
            rule
            for rule in self.rules
            if rule not in self._completed
            and rule.at == minute
            and local.weekday() in rule.weekdays
        ]
        self._completed.update(due)
        await asyncio.gather(*(self._apply(rule) for rule in due))

    async def _apply(self, rule: Schedule) -> None:
        status = await self.manager.get_status(rule.plug_id)
        if status.connection_ok and status.is_on == (rule.action == "on"):
            return
        try:
            await self.manager.control_plug(rule.plug_id, rule.action)
        except PlugControlError as error:
            logger.warning(
                "Scheduled command did not complete: %s",
                error,
                extra={"plug_id": rule.plug_id, "action": rule.action},
            )
