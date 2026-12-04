import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from .config import Integration
from .emotion import Scope, Vector, ZERO, add, clip, decay, scale

API_PREFIX = "ilworkcn.maiweave."
ACTIVITIES: dict[str, Vector] = {
    "work": (-0.02, 0.07, 0.03), "study": (0, 0.06, 0.03), "rest": (0.03, -0.08, 0),
    "meal": (0.04, -0.02, 0), "sleep": (0, -0.10, 0),
}


def timestamp(value) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError, OSError, OverflowError):
        return None


def number(value) -> float | None:
    return value if type(value) in (int, float) and abs(value) <= 100 and isfinite(value) else None


@dataclass(frozen=True)
class Life:
    target: Vector
    until: float
    title: str = ""
    upcoming: str = ""
    mood: float | None = None
    energy: float | None = None


def title(data) -> str:
    return data["title"][:160] if isinstance(data, dict) and isinstance(data.get("title"), str) else ""


def life_status(data, now: float, ttl: float) -> Life | None:
    if (not isinstance(data, dict) or data.get("version") != 1
            or data.get("ready") is not True or data.get("enabled") is not True):
        return None
    queried = timestamp(data.get("queried_at"))
    if queried is None or queried > now + 10 or now >= queried + ttl:
        return None
    expiry = min(now + ttl, queried + ttl)
    current = data.get("current")
    sleeping = data.get("effective_sleeping")
    active = False
    target = ZERO
    kind = None
    if data.get("schedule_enabled") is True and type(sleeping) is bool:
        if isinstance(current, dict):
            start, end = timestamp(current.get("start")), timestamp(current.get("end"))
            active = (start is not None and end is not None and start <= now < end
                      and current.get("status") == "active")
            if active and isinstance(current.get("kind"), str) and current["kind"] != "sleep":
                expiry = min(expiry, end)
                kind = current["kind"]
        if sleeping:
            end = timestamp(data.get("sleep_until"))
            if end is not None and now < end:
                expiry = min(expiry, end)
                kind = "sleep"
        target = ACTIVITIES.get(kind, ZERO)
    next_plan = data.get("next_plan")
    next_start = timestamp(next_plan.get("start")) if isinstance(next_plan, dict) else None
    upcoming = title(next_plan) if next_start is not None and next_start > now else ""
    return Life(target, expiry, title(current) if active else "", upcoming,
                number(data.get("mood")), number(data.get("energy")))


@dataclass(frozen=True)
class Schedule:
    since: float
    start: Vector = ZERO
    target: Vector = ZERO
    until: float = 0

    def at(self, now: float, half_life: float) -> Vector:
        end = min(now, max(self.since, self.until))
        fraction = decay(end - self.since, half_life)
        reached = add(scale(self.start, fraction), scale(self.target, 1 - fraction))
        return scale(reached, decay(now - end, half_life))

    def update(self, now: float, half_life: float, life: Life | None) -> "Schedule":
        target = tuple(clip(value, 0.10) for value in life.target) if life else ZERO
        return Schedule(now, self.at(now, half_life), target, life.until if life else now)


class MaiWeave:
    def __init__(self, api):
        self.api = api
        self.generation = 0
        self.relations: OrderedDict[Scope, tuple[float, int | None]] = OrderedDict()

    def clear(self) -> None:
        self.generation += 1
        self.relations.clear()

    async def call(self, method: str, config: Integration, **params):
        generation = self.generation
        try:
            result = await asyncio.wait_for(self.api.call(API_PREFIX + method, version="1", **params), config.timeout)
        except Exception:
            return None
        return result if generation == self.generation else None

    async def relationship(self, scope: Scope, now: float, config: Integration) -> int | None:
        cached = self.relations.get(scope)
        if cached and now < cached[0]:
            self.relations.move_to_end(scope)
            return cached[1]
        generation = self.generation
        result = await self.call("get_relationship", config, session_id=scope[1], user_id=scope[2])
        if generation != self.generation:
            return None
        level = result.get("intimacy") if isinstance(result, dict) and result.get("found") is True else None
        if type(level) is not int or level not in range(4):
            level = None
        self.relations[scope] = (now + min(60, config.poll_seconds * 2), level)
        self.relations.move_to_end(scope)
        if len(self.relations) > 256:
            self.relations.popitem(last=False)
        return level
