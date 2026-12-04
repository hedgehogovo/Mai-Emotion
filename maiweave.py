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
    current: dict | None = None
    next_plan: dict | None = None
    mood: float | None = None
    energy: float | None = None
    sleeping: bool = False
    schedule_enabled: bool = False


def activity(data) -> dict | None:
    if not isinstance(data, dict) or not isinstance(data.get("title"), str):
        return None
    return {"title": data["title"][:160],
            "location": data["location"][:100] if isinstance(data.get("location"), str) else "",
            "start": timestamp(data.get("start")), "end": timestamp(data.get("end"))}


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
    current_activity = activity(current)
    active = (current_activity is not None and current_activity["start"] is not None
              and current_activity["end"] is not None and current_activity["start"] <= now < current_activity["end"]
              and current.get("status") == "active")
    schedule_enabled = data.get("schedule_enabled") is True
    target = ZERO
    kind = None
    if schedule_enabled and type(sleeping) is bool:
        if active and isinstance(current.get("kind"), str) and current["kind"] != "sleep":
            expiry = min(expiry, current_activity["end"])
            kind = current["kind"]
        if sleeping:
            end = timestamp(data.get("sleep_until"))
            if end is not None and now < end:
                expiry = min(expiry, end)
                kind = "sleep"
        target = ACTIVITIES.get(kind, ZERO)
    next_plan = activity(data.get("next_plan"))
    upcoming = next_plan if next_plan and next_plan["start"] is not None and next_plan["start"] > now else None
    return Life(target, expiry, current_activity if active else None, upcoming,
                number(data.get("mood")), number(data.get("energy")), schedule_enabled and sleeping is True,
                schedule_enabled)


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
        self.relations: OrderedDict[Scope, tuple[float, dict | None]] = OrderedDict()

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
        details = await self.relationship_details(scope, now, config)
        return details["level"] if details else None

    async def relationship_details(self, scope: Scope, now: float, config: Integration) -> dict | None:
        cached = self.relations.get(scope)
        if cached and now < cached[0]:
            self.relations.move_to_end(scope)
            return cached[1]
        generation = self.generation
        result = await self.call("get_relationship", config, session_id=scope[1], user_id=scope[2])
        if generation != self.generation:
            return None
        relation = None
        if isinstance(result, dict) and type(result.get("found")) is bool:
            level = result.get("intimacy")
            if result["found"] is False:
                relation = {"found": False, "level": None}
            elif type(level) is int and level in range(4):
                scores = result.get("scores")
                scores = {name: number(scores.get(name)) for name in ("familiarity", "trust", "closeness")
                          } if isinstance(scores, dict) else {}
                label = result.get("relationship")
                relation = {"found": True, "level": level, "name": label[:120] if isinstance(label, str) else "",
                            "scores": scores}
        self.relations[scope] = (now + (min(60, config.poll_seconds * 2) if relation else 5), relation)
        self.relations.move_to_end(scope)
        if len(self.relations) > 256:
            self.relations.popitem(last=False)
        return relation
