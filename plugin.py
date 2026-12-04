import asyncio
import base64
import hashlib
import json
import time
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
from pathlib import Path

from maibot_sdk import API, ConfigWidget, ConfigWidgetState, HookHandler, MaiBotPlugin
from maibot_sdk.types import HookMode, HookOrder
from pydantic import ValidationError

from .appraisal import (APPRAISAL, CONTROL, IMPACT, KINDS, PROFILE_PROMPT, RELEVANCE,
                        Facts, Incoming, addresses_account, data_prompt, eligible, incoming, parse_result, profile_source)
from .config import EmotionConfig, Profile, Relationship, settings_sections, validate_settings
from .emotion import GLOBAL, LABELS, ZERO, Scope, State, add, describe_pad, event_delta, style_hint
from .maiweave import Life, MaiWeave, Schedule, life_status
from .storage import Store

CONFLICT = {"ok": False, "code": "conflict", "message": "人设或配置已变更。你的修改仍在，请重新载入后核对。"}
PERSONALITY_ERROR = {"ok": False, "message": "暂时无法读取 MaiBot 当前人设，请稍后重试。"}


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Work:
    epoch: int
    received: float
    message: Incoming


@dataclass(frozen=True)
class ReplyTarget:
    scope: Scope
    received: float


class EmotionPlugin(MaiBotPlugin):
    config_model = EmotionConfig
    config_reload_subscriptions = ("bot", "model")
    config_widgets = [ConfigWidget(id="panel_guide", kind="status", label="建议使用麦情绪面板配置")]
    clock = staticmethod(time.time)

    @classmethod
    def build_config_schema(cls, **kwargs) -> dict:
        result = super().build_config_schema(**kwargs)
        for key, section in result["sections"].items():
            section["collapsed"] = key != "plugin"
            for field in section["fields"].values():
                field["label"] = field["description"]
        return result

    async def get_config_widget_state(self) -> dict[str, ConfigWidgetState]:
        return {"panel_guide": ConfigWidgetState(
            text="请在 WebUI 侧栏打开「麦情绪 → 参数配置」。面板可编辑全部运行参数、人设档案和手动关系，首次保存后以面板参数为准。")}

    async def on_load(self) -> None:
        directory = Path(self.ctx.paths.data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.store = Store(directory / "emotion.sqlite3")
        panel = self.store.panel_config()
        self.settings = panel or self.config.model_copy(deep=True)
        self.uses_panel_config = panel is not None
        self.weave = MaiWeave(self.ctx.api)
        self.schedule = Schedule(self.clock())
        self.life: Life | None = None
        self.schedule_sample = ZERO
        self.epoch = 0
        self.key = ""
        self.signature = ""
        self.source: dict = {}
        self.profile = Profile()
        self.active = True
        self.revision = self.store.revision()
        self.profile_lock = asyncio.Lock()
        self.lifecycle_lock = asyncio.Lock()
        self.draft_lock = asyncio.Lock()
        self.calls: deque[float] = deque()
        self.targets: OrderedDict[tuple[str, str], ReplyTarget | None] = OrderedDict()
        self.identities: OrderedDict[tuple[str, str], Scope | None] = OrderedDict()
        self.recent_scopes: OrderedDict[Scope, None] = OrderedDict()
        self.contacts: list[dict] = []
        self.groups: list[dict] = []
        self.directory_until = 0.0
        self.directory_lock = asyncio.Lock()
        self.quotes: OrderedDict[tuple[Scope, str], tuple[float, str]] = OrderedDict()
        self.tasks: list[asyncio.Task] = []
        self.store.prune(self._since())
        await self.refresh_profile()
        self._start_tasks()
        self.ctx.logger.info("麦情绪已加载")

    def _start_tasks(self) -> None:
        self.queue: asyncio.Queue[Work] = asyncio.Queue(maxsize=self.settings.recognition.queue_size)
        self.tasks = [asyncio.create_task(self._maintain())]
        if self.settings.plugin.enabled and self.settings.recognition.enabled:
            self.tasks.append(asyncio.create_task(self._worker()))
        if self.settings.plugin.enabled and self.settings.maiweave.enabled:
            self.tasks.append(asyncio.create_task(self._poll()))

    async def _stop_tasks(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    def _invalidate(self) -> None:
        self.epoch += 1
        self.targets.clear()
        self.identities.clear()
        self.quotes.clear()

    async def on_unload(self) -> None:
        async with self.lifecycle_lock:
            self.active = False
            self._invalidate()
            self.weave.clear()
            await self._stop_tasks()
            self.store.close()
        self.ctx.logger.info("麦情绪已卸载")

    async def on_config_update(self, scope: str, config_data: dict, version: str) -> None:
        async with self.lifecycle_lock:
            if not self.active:
                return
            if scope == "bot":
                await self.refresh_profile()
                return
            if scope == "model":
                self._invalidate()
                return
            if scope != "self" or self.uses_panel_config:
                return
            current = self.config.model_copy(deep=True)
            if current == self.settings:
                return
            self._invalidate()
            self.revision = self.store.advance_revision()
            if self.key and self.settings.dynamics != current.dynamics:
                self.store.checkpoint(self.key, self.clock(), self.profile, self.settings.dynamics)
            await self._apply_settings(current)

    async def _apply_settings(self, current: EmotionConfig) -> None:
        previous = self.settings
        if previous == current:
            return
        self.weave.clear()
        self.life = None
        now = self.clock()
        self.schedule = self.schedule.update(now, previous.maiweave.half_life, None)
        await self._stop_tasks()
        self.settings = current
        self._start_tasks()

    async def refresh_profile(self) -> bool:
        async with self.profile_lock:
            if not self.active:
                return False
            try:
                payload = await asyncio.wait_for(self.ctx.personality.get_current(), 1.5)
            except Exception:
                payload = None
            if not self.active:
                return False
            if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
                if self.signature:
                    self._invalidate()
                    self.signature = ""
                return False
            source = profile_source(payload)
            signature = fingerprint(source)
            if signature != self.signature:
                if self.signature:
                    self.revision = self.store.advance_revision()
                key = fingerprint(source["name"])
                if key != self.key:
                    self.weave.clear()
                    self.life = None
                    self.schedule = Schedule(self.clock())
                    self.schedule_sample = ZERO
                self.key = key
                self.signature = signature
                self.source = source
                self.profile = self.store.profile(key)
                self._invalidate()
            return True

    def _since(self) -> float:
        return self.clock() - 86400 * self.settings.plugin.history_days

    async def _maintain(self) -> None:
        next_prune = self.clock() + 3600
        while True:
            await asyncio.sleep(30)
            try:
                cutoff = self.clock() - 120
                while self.quotes and next(iter(self.quotes.values()))[0] < cutoff:
                    self.quotes.popitem(last=False)
                await self.refresh_profile()
                if self.clock() >= next_prune:
                    self.store.prune(self._since())
                    next_prune = self.clock() + 3600
            except Exception:
                self.ctx.logger.exception("麦情绪清理历史失败")

    async def _poll(self) -> None:
        while True:
            try:
                await self._poll_once()
            except Exception:
                self.ctx.logger.exception("麦情绪更新日程失败")
            await asyncio.sleep(self.settings.maiweave.poll_seconds)

    async def _poll_once(self) -> None:
        config = self.settings.maiweave
        epoch = self.epoch
        raw = await self.weave.call("get_life_status", config)
        if not self.active or epoch != self.epoch or not self.signature:
            return
        now = self.clock()
        self.life = life_status(raw, now, config.poll_seconds * 2)
        self.schedule = self.schedule.update(now, config.half_life, self.life)
        offset = self.schedule.start
        if max(abs(after - before) for before, after in zip(self.schedule_sample, offset)) >= 0.005:
            state = State(now)
            self.store.record_schedule(self.key, state, "schedule", state.pad(self.profile, offset))
            self.schedule_sample = offset

    @staticmethod
    def _remember(mapping: OrderedDict, key, value, limit: int = 512) -> None:
        mapping[key] = value
        mapping.move_to_end(key)
        if len(mapping) > limit:
            mapping.popitem(last=False)

    @HookHandler("chat.receive.after_process", description="旁路识别入站文本事件", mode=HookMode.OBSERVE)
    async def observe_message(self, **kwargs) -> None:
        config = self.settings.recognition
        if (not self.active or not self.signature or not self.settings.plugin.enabled
                or not (config.enabled or self.settings.maiweave.enabled)):
            return
        payload = kwargs.get("message")
        message = incoming(payload, config.max_chars, False)
        if message is None:
            return
        self._remember(self.recent_scopes, message.scope, None, 100)
        if not config.enabled or (config.addressed_groups_only and payload["message_info"].get("group_info") is not None
                                  and not addresses_account(payload)):
            return
        now = self.clock()
        reply_key = (message.scope[1], message.message_id)
        known_scope = self.identities.get(reply_key, message.scope)
        if known_scope != message.scope:
            self._remember(self.identities, reply_key, None)
            self._remember(self.targets, reply_key, None)
        else:
            self._remember(self.identities, reply_key, known_scope)
        if not self.queue.full():
            self.queue.put_nowait(Work(self.epoch, now, message))

    async def _worker(self) -> None:
        while True:
            work = await self.queue.get()
            try:
                await self._assess(work)
            except Exception:
                self.ctx.logger.debug("麦情绪跳过一次未完成的事件评估")
            finally:
                self.queue.task_done()

    async def _assess(self, work: Work) -> None:
        message = work.message
        now = self.clock()
        config = self.settings.recognition
        if (work.epoch != self.epoch or now - work.received > self.settings.reply.freshness
                or self.store.seen(self.key, message.scope, message.message_id)):
            return
        while self.calls and now - self.calls[0] >= 60:
            self.calls.popleft()
        quote = self.quotes.get((message.scope, message.reply_id))
        self._remember(self.quotes, (message.scope, message.message_id), (now, message.text), 96)
        if len(self.calls) >= config.per_minute:
            return
        self.calls.append(now)
        data = {"人设": self._source_for_model(1800), "当前消息": message.text}
        if quote and now - quote[0] <= 120:
            data["所引用的同对象消息"] = quote[1]
        result = await asyncio.wait_for(self.ctx.llm.generate(
            data_prompt(APPRAISAL, data), model=config.model, temperature=0, max_tokens=config.max_tokens),
            config.timeout)
        facts = parse_result(result, Facts)
        if facts is None or not eligible(facts, message.text, config.min_confidence):
            return
        if work.epoch != self.epoch or not await self.refresh_profile() or work.epoch != self.epoch:
            return
        level = self.store.level(message.scope)
        kind = KINDS.get(facts.effect, "") if facts.target in ("bot", "shared") else ""
        if kind and facts.related_to_sender and level is None and self.settings.maiweave.enabled:
            level = await self.weave.relationship(message.scope, self.clock(), self.settings.maiweave)
            if work.epoch != self.epoch or not self.active:
                return
            manual = self.store.level(message.scope)
            if manual is not None:
                level = manual
        now = self.clock()
        if now - work.received > self.settings.reply.freshness:
            return
        state = self.store.state(self.key, message.scope, now).at(now, self.settings.dynamics, self.profile)
        delta = ZERO
        if kind:
            relationship = (level if level is not None else 0) if facts.related_to_sender else 0
            delta = event_delta(kind, RELEVANCE[facts.relevance], IMPACT[facts.impact], CONTROL[facts.control],
                                self.profile, relationship, self.settings.dynamics,
                                self.store.spent(self.key, message.scope, now))
            if kind == "relief":
                pleasure, arousal, dominance = state.deviation
                delta = (min(delta[0], max(0, -pleasure)), max(delta[1], min(0, -arousal)),
                         min(delta[2], max(0, -dominance)))
        updated = state.apply(delta)
        applied = tuple(round(after - before, 12) for before, after in zip(state.deviation, updated.deviation))
        if self.store.record(self.key, message.scope, message.message_id, now, updated, kind,
                             updated.pad(self.profile, self._schedule(now)), applied):
            reply_key = (message.scope[1], message.message_id)
            if self.identities.get(reply_key) == message.scope:
                self._remember(self.targets, reply_key, ReplyTarget(message.scope, work.received))

    def _schedule(self, now: float):
        return self.schedule.at(now, self.settings.maiweave.half_life)

    @HookHandler("maisaka.replyer.before_request", description="追加克制的角色语气提示",
                 mode=HookMode.BLOCKING, order=HookOrder.LATE)
    async def before_reply(self, **kwargs) -> dict:
        config = self.settings.reply
        existing = kwargs.get("extra_prompt")
        if (not self.active or not self.settings.plugin.enabled or not config.enabled or not self.signature
                or kwargs.get("request_type") != "maisaka.replyer" or not isinstance(existing, str)
                or "【麦情绪】" in existing):
            return {"action": "continue"}
        session, message = kwargs.get("session_id"), kwargs.get("reply_message_id")
        if not isinstance(session, str) or not isinstance(message, str):
            return {"action": "continue"}
        target = self.targets.get((session, message))
        now = self.clock()
        if target is None or now - target.received > config.freshness:
            return {"action": "continue"}
        state = self.store.state(self.key, target.scope, now).at(now, self.settings.dynamics, self.profile)
        hint = style_hint(add(state.deviation, self._schedule(now)), self.profile, config.strength, config.threshold)
        if not hint:
            return {"action": "continue"}
        self.ctx.logger.debug("麦情绪已为当前回复附加语气提示")
        return {"action": "continue", "modified_kwargs": {**kwargs, "extra_prompt": "\n".join(filter(None, (existing, hint)))}}

    def _source_for_model(self, limit: int) -> str:
        fields = ("personality", "behavior_style", "reply_style", "group_chat_prompt", "private_chat_prompts")
        share = limit // len(fields)
        return "\n".join(str(self.source[name])[:share] for name in fields if self.source.get(name))

    def _view(self, scope: Scope) -> dict:
        now = self.clock()
        offset = self._schedule(now)
        state = self.store.state(self.key, scope, now).at(now, self.settings.dynamics, self.profile)
        history = self.store.history(self.key, scope, self._since(), 240)
        for point in history:
            point["label"] = LABELS.get(point["kind"], "日程偏移")
        pad = state.pad(self.profile, offset)
        return {"time": now, "pad": pad, "emotion": describe_pad(pad), "history": history, "schedule": offset}

    async def _refresh_directory(self) -> None:
        async with self.directory_lock:
            now = self.clock()
            if now < self.directory_until:
                return
            self.directory_until = now + 30
            try:
                streams = await asyncio.wait_for(self.ctx.chat.get_all_streams(platform="all_platforms"), 1.5)
            except Exception:
                self.directory_until = now + 5
                return
            contacts, groups = {}, {}
            if not isinstance(streams, list):
                return
            for stream in streams:
                if not isinstance(stream, dict):
                    continue
                platform = stream.get("platform")
                session = stream.get("stream_id") or stream.get("session_id")
                if not all(isinstance(value, str) and 0 < len(value) <= 128 for value in (platform, session)):
                    continue
                user = stream.get("user_id")
                if stream.get("is_group_session") or stream.get("group_id"):
                    groups[(platform, session)] = {"platform": platform, "session": session,
                                                  "label": str(stream.get("group_name") or stream.get("group_id") or session)[:120]}
                elif isinstance(user, str) and 0 < len(user) <= 128:
                    scope = (platform, session, user)
                    label = str(stream.get("user_cardname") or stream.get("user_nickname") or user)[:120]
                    contacts[scope] = {"scope": scope, "label": label}
            self.contacts = sorted(contacts.values(), key=lambda item: item["scope"][0] == "internal")[:100]
            self.groups = list(groups.values())[:100]

    def _life_view(self) -> dict | None:
        if not self._linked() or not self.life or self.clock() >= self.life.until:
            return None
        return asdict(self.life)

    def _linked(self) -> bool:
        return self.settings.plugin.enabled and self.settings.maiweave.enabled

    @API("branding", description="读取侧栏图标")
    async def branding(self) -> dict:
        icon = Path(__file__).parent / "assets" / "icon.png"
        return {"src": "data:image/png;base64," + base64.b64encode(icon.read_bytes()).decode("ascii")}

    @API("dashboard", description="读取麦情绪侧栏状态")
    async def dashboard(self) -> dict:
        if not self.active or not await self.refresh_profile():
            return PERSONALITY_ERROR
        await self._refresh_directory()
        if not self.active or not self.signature:
            return PERSONALITY_ERROR
        relationships = self.store.relationships()
        recent = tuple(reversed(self.recent_scopes))
        observed = dict.fromkeys((*recent, *self.store.scopes(self.key, self._since())))
        scopes = dict.fromkeys([*list(observed)[:100], *(row.scope for row in relationships)])
        return {"ok": True, "personality": self.source["name"] or "当前未命名人设", "signature": self.signature,
                "revision": self.revision, "profile": self.profile.model_dump(),
                "relationships": [row.model_dump() for row in relationships], "scopes": list(scopes),
                "contacts": self.contacts, "groups": self.groups,
                "view": self._view(GLOBAL), "weave": self._linked(), "life": self._life_view(),
                "enabled": self.settings.plugin.enabled,
                "recognition": self.settings.recognition.enabled, "reply": self.settings.reply.enabled}

    @API("configuration", description="读取参数配置、人设和手动人物关系")
    async def configuration(self) -> dict:
        snapshot = await self.dashboard()
        if not snapshot["ok"]:
            return snapshot
        return {key: snapshot[key] for key in ("ok", "personality", "signature", "revision", "profile",
                                               "relationships", "scopes", "contacts", "groups")} | {
            "sections": settings_sections(),
            "settings": self._editable_settings(),
        }

    def _editable_settings(self) -> dict:
        return self.settings.model_dump(exclude={"plugin": {"config_version"}})

    @API("view", description="读取指定聊天对象的情绪和历史")
    async def view(self, signature: str, platform: str, session: str, user: str) -> dict:
        if not self.active or signature != self.signature:
            return CONFLICT
        scope = (platform, session, user)
        if scope != GLOBAL and not all(scope):
            return {"ok": False, "message": "请同时选择平台、会话和用户。"}
        epoch = self.epoch
        linked = await self.weave.relationship_details(scope, self.clock(), self.settings.maiweave) \
            if scope != GLOBAL and self._linked() else None
        if not self.active or epoch != self.epoch:
            return CONFLICT
        manual = self.store.level(scope) if scope != GLOBAL else None
        level = linked["level"] if linked and linked["found"] else None
        relation = {"manual": manual, "maiweave": linked, "effective": manual if manual is not None else level}
        return {"ok": True, "view": self._view(scope), "life": self._life_view(),
                "weave": self._linked(), "relation": relation}

    @API("draft", description="从 MaiBot 当前人设生成可编辑草稿")
    async def draft(self, signature: str, revision: int) -> dict:
        if self.draft_lock.locked():
            return {"ok": False, "message": "已有草稿正在生成。"}
        async with self.draft_lock:
            if not await self.refresh_profile():
                return PERSONALITY_ERROR
            if signature != self.signature or revision != self.revision:
                return CONFLICT
            source = self._source_for_model(4200)
            if not source:
                return {"ok": False, "message": "当前人设没有可用于生成的描述，请手动填写。"}
            epoch = self.epoch
            try:
                result = await asyncio.wait_for(self.ctx.llm.generate(
                    data_prompt(PROFILE_PROMPT, {"人设": source}), model=self.settings.recognition.model,
                    temperature=0, max_tokens=self.settings.recognition.draft_max_tokens), 6.5)
            except Exception:
                return {"ok": False, "message": "宿主模型暂时无法生成草稿，请稍后重试。"}
            if not await self.refresh_profile():
                return PERSONALITY_ERROR
            if epoch != self.epoch or signature != self.signature or revision != self.revision:
                return CONFLICT
            profile = parse_result(result, Profile)
            if profile is None:
                return {"ok": False, "message": "模型返回的草稿格式无效，请重试或手动填写。"}
            return {"ok": True, "profile": profile.model_dump()}

    @API("save", description="校验并保存麦情绪参数、人设和手动关系")
    async def save(self, signature: str, revision: int, profile: dict, relationships: list,
                   settings: dict | None = None) -> dict:
        if not await self.refresh_profile():
            return PERSONALITY_ERROR
        try:
            validated = Profile.model_validate(profile)
            panel = validate_settings(settings, self.settings.plugin.config_version) if settings is not None else None
            if profile.keys() != Profile.model_fields.keys() or len(relationships) > 100:
                raise ValueError()
            rows = [Relationship.model_validate(row) for row in relationships]
            if len({row.scope for row in rows}) != len(rows):
                return {"ok": False, "message": "存在重复的平台、会话和用户组合。"}
        except ValidationError as error:
            location = error.errors(include_input=False, include_url=False)[0]["loc"]
            section = next((group for group in settings_sections() if group["id"] == location[0]), None)
            field = next((item for item in section["fields"] if item["id"] == location[-1]), None) if section else None
            message = f"「{field['label']}」的值不在允许范围内。" if field else "档案或手动关系格式不正确，请核对各字段。"
            return {"ok": False, "message": message, "section": section["id"] if section else None}
        except (ValueError, TypeError, AttributeError):
            return {"ok": False, "message": "配置字段不完整，请重新载入后核对。"}
        async with self.lifecycle_lock:
            if not self.active or signature != self.signature:
                return CONFLICT
            if (validated == self.profile and (panel is None or (self.uses_panel_config and panel == self.settings))
                    and sorted(rows, key=lambda row: row.scope) == self.store.relationships()):
                return self._save_receipt()
            if revision != self.revision:
                return CONFLICT
            if not self.store.save(self.key, validated, rows, revision, self.clock(), self.profile, self.settings, panel):
                self.revision = self.store.revision()
                return CONFLICT
            self.profile = validated
            self.revision += 1
            self._invalidate()
            if panel is not None:
                self.uses_panel_config = True
                await self._apply_settings(panel)
            return self._save_receipt()

    def _save_receipt(self) -> dict:
        return {"ok": True, "revision": self.revision, "profile": self.profile.model_dump(),
                "relationships": [row.model_dump() for row in self.store.relationships()],
                "settings": self._editable_settings()}


def create_plugin() -> EmotionPlugin:
    return EmotionPlugin()
