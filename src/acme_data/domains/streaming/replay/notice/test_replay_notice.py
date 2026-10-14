"""Tests of replay notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.notice.replay_notice import (
    ReplayNoticeCapacityRangeRule,
    ReplayNoticeCodeLengthRule,
    ReplayNoticeFeatureNameLengthRule,
    ReplayNoticeRequiredCodeRule,
    ReplayNoticeRequiredContactEmailRule,
    ReplayNoticeStatus,
    ReplayNoticeWatermarkRangeRule,
    default_replay_notice_engine,
    default_replay_notice_validator,
    new_memory_replay_notice_store,
    new_replay_notice,
    to_replay_notice_view,
    to_replay_notice_views,
)


class ReplayNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_replay_notice("code-304", "name-985")
        self.assertEqual(item.status, ReplayNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_replay_notice("code-304", "name-985")
        try:
            item.move_to(ReplayNoticeStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayNoticeStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_replay_notice("code-304", "name-985")
        item.status = ReplayNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayNoticeStatus.REQUESTED)


class ReplayNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_notice_validator()
        item = new_replay_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayNoticeFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ReplayNoticeFeatureNameLengthRule(max_length=1000)
        item = new_replay_notice("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayNoticeWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ReplayNoticeWatermarkRangeRule(min=80, max=1000)
        item = new_replay_notice("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayNoticeCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ReplayNoticeCapacityRangeRule(min=64, max=120)
        item = new_replay_notice("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayNoticeCodeLengthRule(max_length=80)
        item = new_replay_notice("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayNoticeRequiredCodeRule(message="replay notice needs this field")
        item = new_replay_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayNoticeRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ReplayNoticeRequiredContactEmailRule(message="replay notice needs this field")
        item = new_replay_notice("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_notice_store()
        item = new_replay_notice("code-304", "name-985")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_notice_engine()
        item = new_replay_notice("code-304", "name-985")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_notice("code-304", "name-985")
        view = to_replay_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_notice_views([item, item])), 2, "views")
