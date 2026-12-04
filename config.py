from typing import Annotated, Literal

from maibot_sdk import Field, PluginConfigBase
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

Axis = Annotated[float, Field(ge=-1, le=1)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Expression = Literal["restrained", "warm", "direct", "lively"]


class General(PluginConfigBase):
    __ui_label__ = "常规"
    config_version: str = Field(default="1.0.0", description="配置结构版本")
    enabled: bool = Field(default=True, description="启用情绪状态")
    history_days: int = Field(default=7, ge=1, le=30, description="历史保留天数")


class Recognition(PluginConfigBase):
    __ui_label__ = "事件识别"
    enabled: bool = Field(default=False, description="允许将截断的消息文本交给宿主模型评估")
    addressed_groups_only: bool = Field(default=True, description="群聊仅评估明确提及麦麦的消息")
    model: str = Field(default="", max_length=120, description="宿主模型名称，留空使用默认模型")
    max_chars: int = Field(default=600, ge=80, le=1600, description="单条消息读取字数上限")
    max_tokens: int = Field(default=320, ge=192, le=768, description="单次评估输出词元上限")
    per_minute: int = Field(default=12, ge=1, le=60, description="每分钟最多发起的事件评估次数")
    queue_size: int = Field(default=24, ge=1, le=100, description="排队消息数量上限")
    timeout: float = Field(default=4, ge=0.5, le=8, description="单次事件评估超时秒数")
    min_confidence: float = Field(default=0.78, ge=0.65, le=0.99, description="事件评估最低置信度")


class Dynamics(PluginConfigBase):
    __ui_label__ = "情绪动力学"
    short_half_life: int = Field(default=300, ge=30, le=1800, description="短期反应半衰期（秒）")
    mood_half_life: int = Field(default=7200, ge=1800, le=86400, description="慢速心境半衰期（秒）")
    event_cap: float = Field(default=0.18, gt=0, le=0.18, description="每个事件的单轴最大增量")
    burst_cap: float = Field(default=0.30, gt=0, le=0.30, description="同一对象每分钟的单轴累计绝对增量上限")


class Reply(PluginConfigBase):
    __ui_label__ = "对话表达"
    enabled: bool = Field(default=False, description="允许回复时参考情绪状态")
    strength: float = Field(default=0.55, ge=0, le=1, description="表达强度")
    threshold: float = Field(default=0.035, gt=0, le=0.25, description="回复表达最低偏移阈值")
    freshness: int = Field(default=90, ge=10, le=300, description="回复目标评估有效期（秒）")


class Integration(PluginConfigBase):
    __ui_label__ = "MaiWeave 联动"
    enabled: bool = Field(default=False, description="允许只读读取日程和人物关系")
    timeout: float = Field(default=1.4, ge=0.2, le=4, description="单次查询超时秒数")
    poll_seconds: int = Field(default=30, ge=10, le=300, description="日程刷新间隔（秒）")
    half_life: int = Field(default=180, ge=30, le=1800, description="日程偏移趋近或回归的半衰期（秒）")


class EmotionConfig(PluginConfigBase):
    __ui_label__ = "麦情绪"
    plugin: General = Field(default_factory=General)
    recognition: Recognition = Field(default_factory=Recognition)
    dynamics: Dynamics = Field(default_factory=Dynamics)
    reply: Reply = Field(default_factory=Reply)
    maiweave: Integration = Field(default_factory=Integration)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    pleasure: Axis = Field(default=0, description="常态愉悦度")
    arousal: Axis = Field(default=0, description="常态唤醒度")
    dominance: Axis = Field(default=0, description="常态掌控感")
    sensitivity: float = Field(default=1, ge=0, le=1.5, description="反应敏感度")
    recovery: float = Field(default=1, ge=0.5, le=2, description="恢复速度倍率")
    restraint: float = Field(default=0.5, ge=0, le=1, description="表达克制度")
    expression: Expression = Field(default="restrained", description="表达方式")

    @property
    def baseline(self) -> tuple[float, float, float]:
        return self.pleasure, self.arousal, self.dominance


class Relationship(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    platform: Identifier = Field(description="平台")
    session: Identifier = Field(description="会话 ID")
    user: Identifier = Field(description="用户 ID")
    level: Literal[0, 1, 2, 3] = Field(description="关系等级")

    @field_validator("level", mode="before")
    @classmethod
    def validate_level(cls, value):
        if type(value) is not int:
            raise ValueError("关系等级必须为整数")
        return value

    @property
    def scope(self) -> tuple[str, str, str]:
        return self.platform, self.session, self.user
