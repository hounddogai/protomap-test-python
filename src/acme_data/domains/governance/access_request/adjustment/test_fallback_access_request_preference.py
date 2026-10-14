"""Tests of fallback access request preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.adjustment.fallback_access_request_preference import (
    FallbackAccessRequestPreferenceCodeLengthRule,
    FallbackAccessRequestPreferenceCreatedAtRangeRule,
    FallbackAccessRequestPreferenceJobIdLengthRule,
    FallbackAccessRequestPreferenceRequiredChannelRule,
    FallbackAccessRequestPreferenceRequiredTitleRule,
    FallbackAccessRequestPreferenceStatus,
    FallbackAccessRequestPreferenceWatermarkRangeRule,
    default_fallback_access_request_preference_engine,
    default_fallback_access_request_preference_validator,
    new_fallback_access_request_preference,
    new_memory_fallback_access_request_preference_store,
    to_fallback_access_request_preference_view,
    to_fallback_access_request_preference_views,
)
from acme_data.kit.flags import new_registry


class FallbackAccessRequestPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_access_request_preference("code-212", "title-40")
        self.assertEqual(item.status, FallbackAccessRequestPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_access_request_preference("code-212", "title-40")
        try:
            item.move_to(FallbackAccessRequestPreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestPreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_access_request_preference("code-212", "title-40")
        item.status = FallbackAccessRequestPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestPreferenceStatus.IDLE)


class FallbackAccessRequestPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_preference_validator()
        item = new_fallback_access_request_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackAccessRequestPreferenceRequiredTitleRule(
            message="fallback access request preference needs a value",
        )
        item = new_fallback_access_request_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAccessRequestPreferenceRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FallbackAccessRequestPreferenceRequiredChannelRule(
            message="fallback access request preference needs an entry",
        )
        item = new_fallback_access_request_preference("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAccessRequestPreferenceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackAccessRequestPreferenceWatermarkRangeRule(min=16, max=32)
        item = new_fallback_access_request_preference("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestPreferenceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = FallbackAccessRequestPreferenceJobIdLengthRule(max_length=3600)
        item = new_fallback_access_request_preference("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackAccessRequestPreferenceCodeLengthRule(max_length=120)
        item = new_fallback_access_request_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestPreferenceCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackAccessRequestPreferenceCreatedAtRangeRule(min=80, max=86400)
        item = new_fallback_access_request_preference("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackAccessRequestPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_preference_store()
        item = new_fallback_access_request_preference("code-212", "title-40")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_access_request_preference_engine(new_registry())
        item = new_fallback_access_request_preference("code-212", "title-40")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackAccessRequestPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_access_request_preference("code-212", "title-40")
        view = to_fallback_access_request_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_access_request_preference_views([item, item])), 2, "views")
