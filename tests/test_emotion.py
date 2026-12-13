import asyncio
import importlib.util
import json
import logging
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "test_mai_emotion_plugin", ROOT / "plugin.py", submodule_search_locations=[str(ROOT)])
PACKAGE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PACKAGE
SPEC.loader.exec_module(PACKAGE)

from test_mai_emotion_plugin import create_plugin
from test_mai_emotion_plugin.appraisal import incoming
from test_mai_emotion_plugin.config import Dynamics, EmotionConfig, Integration, Profile
from test_mai_emotion_plugin.emotion import MOOD_BOUND, SHORT_BOUND, ZERO, State, describe_pad, event_delta, style_hint
from test_mai_emotion_plugin.maiweave import MaiWeave, Schedule, life_status
from test_mai_emotion_plugin.storage import Store

NOW = 1_800_000_000
SCOPE = ("qq", "group", "user")


def iso(time):
    return datetime.fromtimestamp(time, UTC).isoformat()


def life(**updates):
    return {"version": 1, "ready": True, "enabled": True, "queried_at": iso(NOW),
            "schedule_enabled": True, "effective_sleeping": False,
            "current": {"start": iso(NOW - 1), "end": iso(NOW + 30),
                        "kind": "study", "title": "读书", "status": "active"}, **updates}


def message(text="我们的演出取消了", *, user="user", platform="qq", identifier="event"):
    return {"platform": platform, "session_id": "group", "message_id": identifier, "account_id": "bot",
            "message_info": {"user_info": {"user_id": user}, "group_info": {"group_id": "123"}},
            "is_at": False, "is_mentioned": False, "processed_plain_text": text,
            "raw_message": [{"type": "at", "data": {"target_user_id": "bot"}}]}


def completion(facts):
    return {"success": True, "response": json.dumps(facts, ensure_ascii=False)}


def appraisal(text, **updates):
    return completion({"target": "shared", "effect": "loss", "relevance": "high", "impact": "large",
                       "control": "low", "confidence": 0.96, "scene": "social", "evidence": text,
                       "related_to_sender": True, **updates})


class EngineTests(unittest.TestCase):
    def test_pad_directions_neutral_decay_and_relations(self):
        dynamics, profile = Dynamics(), Profile()
        args = (1, 0.40, 0, profile)
        self.assertGreater(event_delta("joy", *args, 0, dynamics, ZERO)[0], 0)
        self.assertEqual(event_delta("none", *args, 3, dynamics, ZERO), ZERO)
        fear = event_delta("fear", *args, 0, dynamics, ZERO)
        anger = event_delta("anger", *args, 0, dynamics, ZERO)
        self.assertLess(fear[0], 0)
        self.assertGreater(anger[2], 0)
        self.assertLess(fear[2], 0)
        magnitudes = [abs(event_delta("fear", 0.65, 0.25, 0, profile, level, dynamics, ZERO)[0])
                      for level in range(4)]
        self.assertEqual(magnitudes, sorted(set(magnitudes)))
        state = State(NOW).apply(fear)
        self.assertAlmostEqual(state.at(NOW + 300, dynamics, profile).short[0], state.short[0] / 2)
        self.assertAlmostEqual(state.at(NOW + 7200, dynamics, profile).mood[0], state.mood[0] / 2)
        self.assertEqual(state.at(NOW - 1, dynamics, profile), state)

    def test_burst_limit_and_persisted_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            dynamics, profile = Dynamics(), Profile(sensitivity=1.5)
            db = Store(path)
            for index in range(3):
                now = NOW + index
                delta = event_delta("fear", 1, 1, 0, profile, 3, dynamics, db.spent("profile", SCOPE, now))
                self.assertTrue(all(abs(value) <= 0.18 for value in delta))
                state = db.state("profile", SCOPE, now).at(now, dynamics, profile).apply(delta)
                self.assertTrue(db.record("profile", SCOPE, str(index), now, state, "fear", state.pad(profile), delta))
            self.assertAlmostEqual(db.spent("profile", SCOPE, NOW + 4)[0], 0.30)
            self.assertEqual(db.spent("profile", SCOPE, NOW + 62), ZERO)
            db.close()
            db = Store(path)
            try:
                self.assertTrue(db.seen("profile", SCOPE, "0"))
                self.assertFalse(db.record("profile", SCOPE, "0", NOW, State(NOW), "fear", ZERO, ZERO))
                self.assertLess(db.state("profile", SCOPE, NOW + 100).pad(profile)[0], 0)
                db.prune(NOW + 600)
                self.assertFalse(db.seen("profile", SCOPE, "0"))
            finally:
                db.close()

    def test_sustained_events_and_legacy_offsets_recover_without_hidden_saturation(self):
        dynamics, profile = Dynamics(), Profile(sensitivity=1.5)
        state = State(NOW)
        for minute in range(8 * 60):
            state = state.at(NOW + 60 * minute, dynamics, profile).apply((-0.18, 0.18, -0.18))
        self.assertEqual(state.short, (-SHORT_BOUND, SHORT_BOUND, -SHORT_BOUND))
        self.assertEqual(state.mood, (-MOOD_BOUND, MOOD_BOUND, -MOOD_BOUND))
        self.assertAlmostEqual(state.at(state.updated + 300, dynamics, profile).short[0], -SHORT_BOUND / 2)
        legacy = State(NOW, (-4, 8, -2), (-9, 3, -1))
        recovered = legacy.at(NOW + 7200, dynamics, profile)
        self.assertAlmostEqual(recovered.mood[0], -MOOD_BOUND / 2)
        self.assertLess(max(map(abs, recovered.short)), 0.000001)
        for original, remaining in zip(state.deviation, state.at(state.updated + 14400, dynamics, profile).deviation):
            self.assertLess(abs(remaining), abs(original))

    def test_style_depends_on_profile_and_threshold(self):
        deviation = (-0.2, 0.1, 0)
        direct = style_hint(deviation, Profile(restraint=0, expression="direct"), 1, 0.035)
        lively = style_hint(deviation, Profile(restraint=0, expression="lively"), 1, 0.035)
        self.assertIn("直接", direct)
        self.assertIn("俏皮", lively)
        self.assertEqual(style_hint(deviation, Profile(restraint=1), 1, 0.035), "")

    def test_group_uses_host_mention_segment(self):
        payload = message()
        self.assertEqual(incoming(payload, 100, True).scope, SCOPE)
        payload["raw_message"][0]["data"]["target_user_id"] = "other"
        self.assertIsNone(incoming(payload, 100, True))
        self.assertIsNotNone(incoming(payload, 100, False))
        self.assertIsNone(incoming(message(user="bot"), 100, False))

    def test_daily_schedule_uses_effective_sleep_and_time(self):
        day = life_status(life(), NOW, 60)
        self.assertEqual(day.until, NOW + 30)
        self.assertGreater(day.target[1], 0)
        self.assertEqual(life_status(life(), NOW + 30, 60).target, ZERO)
        self.assertIsNone(life_status(life(), NOW + 60, 60))
        scheduled_sleep = dict(life()["current"], kind="sleep")
        self.assertEqual(life_status(life(current=scheduled_sleep, schedule_enabled=False,
                                          effective_sleeping=True, sleep_until=iso(NOW + 30)), NOW, 60).target, ZERO)
        self.assertEqual(life_status(life(current=scheduled_sleep), NOW, 60).target, ZERO)
        self.assertLess(life_status(life(current=None, effective_sleeping=True,
                                         sleep_until=iso(NOW + 30)), NOW, 60).target[1], 0)
        offset = Schedule(NOW).update(NOW, 30, day)
        self.assertAlmostEqual(offset.at(NOW + 30, 30)[1], 0.03)
        self.assertAlmostEqual(offset.at(NOW + 60, 30)[1], 0.015)
        next_plan = {"title": "午饭", "start": iso(NOW + 60), "end": iso(NOW + 120), "location": "厨房"}
        self.assertEqual(life_status(life(next_plan=next_plan), NOW, 60).next_plan["location"], "厨房")

    def test_plugin_icon_matches_manifest_and_host_size_limit(self):
        manifest = json.loads((ROOT / "_manifest.json").read_text(encoding="utf-8"))
        icon = ROOT / manifest["display"]["icon"]["value"]
        self.assertLessEqual(icon.stat().st_size, 512 * 1024)
        self.assertEqual(icon.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_manifest_declares_required_webui_capabilities(self):
        manifest = json.loads((ROOT / "_manifest.json").read_text(encoding="utf-8"))
        webui = json.loads((ROOT / "webui.json").read_text(encoding="utf-8"))
        self.assertLessEqual(set(webui["required_capabilities"]), set(manifest["capabilities"]))

    def test_manifest_requires_baseline_but_does_not_pin_host_or_sdk(self):
        manifest = json.loads((ROOT / "_manifest.json").read_text(encoding="utf-8"))
        for component, baseline, upgrade in (
            ("host_application", (1, 4, 9), (2, 0, 0)),
            ("sdk", (2, 23, 0), (3, 0, 0)),
        ):
            with self.subTest(component=component):
                minimum = manifest[component]["min_version"]
                maximum = manifest[component]["max_version"]
                self.assertRegex(minimum, r"^\d+\.\d+\.\d+$")
                self.assertRegex(maximum, r"^\d+\.\d+\.\d+$")
                self.assertEqual(tuple(map(int, minimum.split("."))), baseline)
                self.assertGreaterEqual(tuple(map(int, maximum.split("."))), upgrade)

    def test_pad_interpretation_uses_all_three_axes_and_neutral_band(self):
        self.assertEqual(describe_pad((0.02, 0.04, -0.06))["label"], "平静")
        self.assertEqual(describe_pad((0.4, 0.3, 0.1))["label"], "欣喜")
        self.assertEqual(describe_pad((0.4, -0.3, 0.1))["label"], "放松")
        self.assertEqual(describe_pad((-0.4, 0.3, 0.2))["label"], "恼火")
        self.assertEqual(describe_pad((-0.4, 0.3, -0.2))["label"], "担忧")
        self.assertEqual(describe_pad((-0.1, 0.02, -0.03))["intensity"], "轻微")


class PluginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.name = "克制"
        self.now = NOW
        self.context = SimpleNamespace(
            paths=SimpleNamespace(data_dir=Path(directory.name)), logger=logging.getLogger("test_mai_emotion"),
            api=SimpleNamespace(call=AsyncMock(return_value={"found": False})),
            personality=SimpleNamespace(get_current=AsyncMock(side_effect=self.personality)),
            llm=SimpleNamespace(generate=AsyncMock()), chat=SimpleNamespace(get_all_streams=AsyncMock(return_value=[])))
        self.plugin = await self.open_plugin()

    async def personality(self):
        return {"name": self.name, "personality": "会认真对待共同排练。", "reply_style": "克制"}

    async def open_plugin(self):
        plugin = create_plugin()
        plugin._set_context(self.context)
        plugin.set_plugin_config(EmotionConfig(recognition={"enabled": True}, reply={"enabled": True}).model_dump())
        plugin.clock = lambda: self.now
        await plugin.on_load()
        return plugin

    async def asyncTearDown(self):
        await self.plugin.on_unload()

    async def assess(self, payload, result):
        self.context.llm.generate.return_value = result
        await self.plugin.observe_message(message=payload)
        await self.plugin.queue.join()

    async def reply(self, identifier="event", existing="其他插件内容"):
        return await self.plugin.before_reply(session_id="group", reply_message_id=identifier,
                                              request_type="maisaka.replyer", extra_prompt=existing)

    async def test_group_platform_isolation_duplicate_and_conservative_reply(self):
        text = "我们的演出取消了"
        await self.assess(message(text), appraisal(text))
        changed = await self.reply()
        self.assertIn("其他插件内容\n【麦情绪】", changed["modified_kwargs"]["extra_prompt"])
        self.assertEqual(await self.reply(existing=changed["modified_kwargs"]["extra_prompt"]), {"action": "continue"})
        await self.assess(message(text), appraisal(text))
        self.assertEqual(self.context.llm.generate.await_count, 1)
        self.assertEqual(len(self.plugin._view(SCOPE)["history"]), 1)
        self.assertEqual(self.plugin._view(("qq", "group", "other"))["pad"], ZERO)
        self.assertEqual(self.plugin._view(("telegram", "group", "user"))["pad"], ZERO)
        await self.assess(message(text, platform="telegram"), appraisal(text))
        self.assertEqual(await self.reply(), {"action": "continue"})
        self.assertEqual((await self.plugin.dashboard())["view"]["pad"], ZERO)

    async def test_neutral_facts_support_and_low_confidence(self):
        text = "我们排练了一周的演出取消了"
        await self.assess(message(text), appraisal(text))
        self.assertIn("modified_kwargs", await self.reply())
        state = self.plugin._view(SCOPE)["pad"]
        for identifier, text, changes in [
            ("facts", "文件怎么恢复", {"scene": "facts"}),
            ("support", "我失业了", {"scene": "support"}),
            ("unclear", "真棒，又取消了", {"confidence": 0.6}),
            ("invalid", "我觉得挺好", {"evidence": "不存在的原文"}),
        ]:
            if identifier == "invalid":
                result = appraisal(changes["evidence"])
            else:
                result = appraisal(text, **changes)
            await self.assess(message(text, identifier=identifier), result)
            self.assertEqual(await self.reply(identifier), {"action": "continue"})
        text = "今天天气不错"
        await self.assess(message(text, identifier="neutral"), appraisal(text, effect="none"))
        self.assertEqual(self.plugin._view(SCOPE)["pad"], state)
        self.assertEqual(len(self.plugin._view(SCOPE)["history"]), 1)

    async def test_local_relationship_takes_priority_and_unrelated_sender_is_neutral(self):
        data = await self.plugin.dashboard()
        related = {"platform": "qq", "session": "group", "user": "user", "level": 3}
        await self.plugin.save(data["signature"], data["revision"], data["profile"], [related])
        self.plugin.settings.maiweave.enabled = True
        text = "我们的演出取消了"
        await self.assess(message(text), appraisal(text, impact="small"))
        await self.assess(message(text, user="other"), appraisal(text, impact="small", related_to_sender=False))
        self.context.api.call.assert_not_awaited()
        related_pad = self.plugin._view(SCOPE)["pad"]
        unrelated_pad = self.plugin._view(("qq", "group", "other"))["pad"]
        self.assertLess(related_pad[0], unrelated_pad[0])

    async def test_profile_draft_save_restart_and_revision_conflict(self):
        data = await self.plugin.dashboard()
        self.context.llm.generate.return_value = completion(Profile(pleasure=-0.2, expression="lively").model_dump())
        draft = await self.plugin.draft(data["signature"], data["revision"])
        self.assertTrue(draft["ok"])
        self.assertEqual(self.context.llm.generate.await_args.kwargs["max_tokens"], 1536)
        self.assertEqual((await self.plugin.dashboard())["profile"]["pleasure"], 0)
        relation = {"platform": "qq", "session": "group", "user": "user", "level": 3}
        saved = await self.plugin.save(data["signature"], data["revision"], draft["profile"], [relation])
        self.assertTrue(saved["ok"])
        self.assertFalse((await self.plugin.save(data["signature"], data["revision"], data["profile"], []))["ok"])
        await self.plugin.on_unload()
        self.plugin = await self.open_plugin()
        after = await self.plugin.dashboard()
        self.assertEqual(after["profile"]["pleasure"], -0.2)
        self.assertEqual(after["relationships"], [relation])
        self.assertEqual(after["revision"], saved["revision"])

    async def test_panel_settings_cover_all_sections_and_persist_across_reload(self):
        data = await self.plugin.configuration()
        self.assertTrue(all(
            set(data["settings"][group["id"]]) == {field["id"] for field in group["fields"]}
            for group in data["sections"]))
        declaration = json.loads((ROOT / "webui.json").read_text(encoding="utf-8"))
        binding = next(page for page in declaration["pages"] if page["id"] == "configuration")["actions"]["save"]
        self.assertEqual(set(binding["parameters"]["settings"]["properties"]), set(data["settings"]))
        for key, spec in binding["parameters"]["settings"]["properties"].items():
            self.assertEqual(set(spec["properties"]), set(data["settings"][key]))
        data["settings"]["plugin"]["history_days"] = 14
        data["settings"]["reply"]["strength"] = 0.21
        saved = await self.plugin.save(
            data["signature"], data["revision"], data["profile"], data["relationships"], data["settings"])
        self.assertTrue(saved["ok"])
        await self.plugin.on_unload()
        self.plugin = await self.open_plugin()
        self.assertEqual(self.plugin.settings.plugin.history_days, 14)
        self.assertEqual(self.plugin.settings.reply.strength, 0.21)
        await self.plugin.on_config_update("self", {}, "legacy")
        self.assertEqual(self.plugin.settings.plugin.history_days, 14)
        widget = await self.plugin.get_config_widget_state()
        self.assertIn("参数配置", widget["panel_guide"].text)

    async def test_linked_view_reads_details_even_with_manual_override(self):
        official = {"found": True, "intimacy": 2, "relationship": "朋友",
                    "scores": {"familiarity": 15, "trust": 7, "closeness": 4}}
        self.context.api.call.return_value = official
        data = await self.plugin.dashboard()
        relationship = {"platform": "qq", "session": "group", "user": "user", "level": 0}
        self.assertTrue((await self.plugin.save(data["signature"], data["revision"], data["profile"], [relationship]))["ok"])
        self.plugin.settings.maiweave.enabled = True
        self.plugin.life = life_status(life(), NOW, 60)
        view = await self.plugin.view(data["signature"], *SCOPE)
        self.assertEqual(view["life"]["current"]["title"], "读书")
        self.assertEqual(view["relation"]["maiweave"]["name"], "朋友")
        self.assertEqual(view["relation"]["maiweave"]["scores"]["trust"], 7)
        self.assertEqual(view["relation"]["effective"], 0)
        self.context.api.call.assert_awaited_once_with(
            "ilworkcn.maiweave.get_relationship", version="1", session_id="group", user_id="user")
        self.plugin.settings.maiweave.enabled = False
        view = await self.plugin.view(data["signature"], *SCOPE)
        self.assertIsNone(view["relation"]["maiweave"])
        self.assertIsNone(view["life"])

    async def test_maiweave_contacts_cover_preexisting_chat_and_use_exact_host_scope(self):
        self.context.chat.get_all_streams.return_value = [
            {"platform": "qq", "stream_id": "existing-private", "user_id": "account", "user_nickname": "测试人物"},
            {"platform": "qq", "stream_id": "existing-group", "group_id": "group-number", "user_id": "group-number"},
        ]
        self.context.api.call.return_value = {"version": 1, "found": True, "intimacy": 1, "relationship": "朋友"}
        data = await self.plugin.dashboard()
        self.assertEqual(data["scopes"], [])
        self.assertEqual(data["contacts"], [{"scope": ("qq", "existing-private", "account"), "label": "测试人物"}])
        self.assertEqual(data["groups"][0]["session"], "existing-group")
        self.plugin.settings.maiweave.enabled = True
        result = await self.plugin.view(data["signature"], *data["contacts"][0]["scope"])
        self.assertEqual(result["relation"]["effective"], 1)
        self.assertEqual(result["view"]["emotion"]["label"], "平静")
        self.context.api.call.assert_awaited_once_with(
            "ilworkcn.maiweave.get_relationship", version="1", session_id="existing-private", user_id="account")

    async def test_save_replay_returns_latest_values_and_invalid_save_changes_nothing(self):
        data = await self.plugin.configuration()
        payload = [data["signature"], data["revision"], data["profile"], data["relationships"], data["settings"]]
        data["settings"]["reply"]["threshold"] = 0
        invalid = await self.plugin.save(*payload)
        self.assertFalse(invalid["ok"])
        self.assertEqual(invalid["section"], "reply")
        self.assertEqual(self.plugin.revision, data["revision"])
        data["settings"]["reply"]["threshold"] = 0.045
        saved = await self.plugin.save(*payload)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["settings"]["reply"]["threshold"], 0.045)
        self.assertEqual(await self.plugin.save(*payload), saved)

    async def test_personality_changes_during_generation(self):
        data = await self.plugin.dashboard()
        entered, released = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            entered.set()
            await released.wait()
            return completion(Profile().model_dump())

        self.context.llm.generate.side_effect = delayed
        pending = asyncio.create_task(self.plugin.draft(data["signature"], data["revision"]))
        await entered.wait()
        self.name = "活泼"
        released.set()
        self.assertFalse((await pending)["ok"])
        self.assertFalse((await self.plugin.save(data["signature"], data["revision"], data["profile"], []))["ok"])
        self.assertEqual((await self.plugin.dashboard())["personality"], "活泼")

    async def test_weave_timeout_not_found_and_stale_lookup(self):
        config = Integration(enabled=True, timeout=0.2)
        adapter = MaiWeave(self.context.api)
        self.assertIsNone(await adapter.relationship(SCOPE, NOW, config))
        self.context.api.call.assert_awaited_once_with(
            "ilworkcn.maiweave.get_relationship", version="1", session_id="group", user_id="user")
        entered, released = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            entered.set()
            await released.wait()
            return {"found": True, "intimacy": 3}

        self.context.api.call.side_effect = delayed
        self.assertIsNone(await adapter.relationship(SCOPE, NOW + 100, config))
        entered.clear()
        pending = asyncio.create_task(adapter.relationship(SCOPE, NOW + 200, config))
        await entered.wait()
        adapter.clear()
        released.set()
        self.assertIsNone(await pending)
        self.assertEqual(len(adapter.relations), 0)

    async def test_disable_weave_discards_in_flight_schedule(self):
        entered, released = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            entered.set()
            await released.wait()
            return life()

        self.context.api.call.side_effect = delayed
        settings = self.plugin.settings.model_copy(deep=True)
        settings.maiweave.enabled = True
        self.plugin.set_plugin_config(settings.model_dump())
        await self.plugin.on_config_update("self", {}, "on")
        await entered.wait()
        settings.maiweave.enabled = False
        self.plugin.set_plugin_config(settings.model_dump())
        await self.plugin.on_config_update("self", {}, "off")
        released.set()
        await asyncio.sleep(0)
        self.assertIsNone(self.plugin.life)
        self.assertEqual(self.plugin._schedule(NOW + 60), ZERO)
        self.assertEqual(await self.reply(), {"action": "continue"})


if __name__ == "__main__":
    unittest.main()
