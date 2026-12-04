from dataclasses import dataclass
from typing import TypeAlias

from .config import Dynamics, Profile

Vector: TypeAlias = tuple[float, float, float]
Scope: TypeAlias = tuple[str, str, str]
ZERO: Vector = (0.0, 0.0, 0.0)
GLOBAL: Scope = ("", "", "")
RELATION = (0.75, 0.90, 1.05, 1.20)
SHORT_BOUND = 0.35
MOOD_BOUND = 0.20
EMOTIONS: dict[str, Vector] = {
    "joy": (0.40, 0.20, 0.10),
    "gratitude": (0.40, 0.20, -0.30),
    "disappointment": (-0.30, 0.10, -0.40),
    "anger": (-0.51, 0.59, 0.25),
    "fear": (-0.64, 0.60, -0.43),
    "relief": (0.20, -0.30, 0.40),
}
LABELS = {
    "joy": "欣喜", "gratitude": "感激", "disappointment": "失落", "anger": "恼火",
    "fear": "担忧", "relief": "松一口气", "schedule": "日程偏移",
}


def clip(value: float, bound: float) -> float:
    return max(-bound, min(bound, value))


def add(*vectors: Vector) -> Vector:
    return tuple(map(sum, zip(*vectors)))


def scale(vector: Vector, factor: float) -> Vector:
    return tuple(value * factor for value in vector)


def decay(elapsed: float, half_life: float) -> float:
    return 2 ** (-max(0.0, elapsed) / half_life)


def describe_pad(pad: Vector) -> dict:
    pleasure, arousal, dominance = pad
    magnitude = max(map(abs, pad))
    if magnitude < 0.085:
        return {"label": "平静", "intensity": "接近中性",
                "description": "愉悦度、唤醒度和掌控感都接近中点，整体情绪较平稳。", "tone": "neutral"}
    if pleasure >= 0.075:
        if arousal >= 0.12:
            label, detail = "欣喜", "愉悦度偏高，精神也较活跃。"
        elif arousal <= -0.08:
            label, detail = "放松", "愉悦度偏高，精神处在较舒缓的状态。"
        else:
            label, detail = "愉快", "整体体验偏正向，精神激活程度适中。"
        tone = "pleasant"
    elif pleasure <= -0.075:
        if arousal >= 0.12:
            label, detail = ("恼火", "感受偏负向、精神较活跃，掌控感尚在。") if dominance >= 0.10 else (
                "担忧", "感受偏负向、精神较活跃，掌控感不足以缓解紧张。")
        elif arousal <= -0.08:
            label, detail = "低落", "感受偏负向，精神激活程度较低。"
        else:
            label, detail = "失落", "感受偏负向，精神激活程度适中。"
        tone = "unpleasant"
    elif arousal >= 0.12:
        label, detail = ("振奋", "精神较活跃，掌控感也偏高。") if dominance >= 0.10 else (
            "警觉", "精神较活跃，愉悦度仍在中性附近。")
        tone = "alert"
    elif arousal <= -0.08:
        label, detail, tone = "倦怠", "精神激活程度较低，愉悦度仍在中性附近。", "neutral"
    elif dominance >= 0.085:
        label, detail, tone = "从容", "愉悦度接近中性，掌控感较高。", "neutral"
    elif dominance <= -0.085:
        label, detail, tone = "不安", "愉悦度接近中性，掌控感偏低。", "alert"
    else:
        label, detail, tone = "警觉", "精神略活跃，愉悦度和掌控感接近中点。", "alert"
    intensity = "轻微" if magnitude < 0.25 else "中等" if magnitude < 0.60 else "明显"
    return {"label": label, "intensity": intensity, "description": detail, "tone": tone}


@dataclass(frozen=True)
class State:
    updated: float
    short: Vector = ZERO
    mood: Vector = ZERO

    def at(self, now: float, config: Dynamics, profile: Profile) -> "State":
        now = max(now, self.updated)
        elapsed = (now - self.updated) * profile.recovery
        short = tuple(clip(value, SHORT_BOUND) for value in self.short)
        mood = tuple(clip(value, MOOD_BOUND) for value in self.mood)
        return State(now, scale(short, decay(elapsed, config.short_half_life)),
                     scale(mood, decay(elapsed, config.mood_half_life)))

    def apply(self, delta: Vector) -> "State":
        short = tuple(clip(value, SHORT_BOUND) for value in add(self.short, scale(delta, 0.8)))
        mood = tuple(clip(value, MOOD_BOUND) for value in add(self.mood, scale(delta, 0.2)))
        return State(self.updated, short, mood)

    @property
    def deviation(self) -> Vector:
        return add(self.short, self.mood)

    def pad(self, profile: Profile, schedule: Vector = ZERO) -> Vector:
        return tuple(clip(value, 1) for value in add(profile.baseline, schedule, self.deviation))


def event_delta(kind: str, relevance: float, impact: float, control: float, profile: Profile,
                level: int, dynamics: Dynamics, spent: Vector) -> Vector:
    direction = EMOTIONS.get(kind, ZERO)
    adjusted = (direction[0], direction[1], direction[2] * (1 + control * 0.25))
    weighted = scale(adjusted, relevance * impact * profile.sensitivity * RELATION[level])
    return tuple(clip(value, min(dynamics.event_cap, max(0, dynamics.burst_cap - used)))
                 for value, used in zip(weighted, spent))


EXPRESSION = {
    "restrained": ("沿用原有冷静措辞", "措辞稍收一点"),
    "warm": ("语气可稍暖一点", "措辞可更柔和一点"),
    "direct": ("措辞可稍利落一点", "少用玩笑，措辞可稍直接一点"),
    "lively": ("语气可稍轻快一点", "俏皮话可以少一点"),
}


def style_hint(deviation: Vector, profile: Profile, strength: float, threshold: float) -> str:
    pleasure, arousal, dominance = deviation
    weight = strength * (1 - profile.restraint)
    magnitude = max(abs(pleasure), abs(arousal), abs(dominance)) * weight
    if magnitude < threshold:
        return ""
    positive, negative = EXPRESSION[profile.expression]
    cue = positive if pleasure > 0.025 else negative if pleasure < -0.025 else (
        "回应节奏可稍放缓" if arousal < 0 else "措辞可稍集中"
    )
    if magnitude < 2 * threshold:
        cue = {
            "restrained": "沿用原有语气，略收半分" if pleasure < -0.025 else "沿用原有语气，变化极轻",
            "warm": "保留原有亲切感，语气仅略微放轻",
            "direct": "保留原有直接程度，措辞仅略微收紧",
            "lively": "保留原有活泼感，玩笑密度仅微调",
        }[profile.expression]
    return f"【麦情绪】沿用当前人设和回复意图，仅在自然合适时{cue}。"
