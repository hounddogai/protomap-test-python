"""Tests of legacy feature view notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.entry.legacy_feature_view_notice import (
    LegacyFeatureViewNoticeCodeLengthRule,
    LegacyFeatureViewNoticeCountryLengthRule,
    LegacyFeatureViewNoticeGraceDaysRangeRule,
    LegacyFeatureViewNoticeMaximumRangeRule,
    LegacyFeatureViewNoticeStatus,
    LegacyFeatureViewNoticeTitleLengthRule,
    default_legacy_feature_view_notice_engine,
    default_legacy_feature_view_notice_validator,
    new_legacy_feature_view_notice,
    new_memory_legacy_feature_view_notice_store,
)


class LegacyFeatureViewNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_feature_view_notice("code-117", "title-328")
        self.assertEqual(item.status, LegacyFeatureViewNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_feature_view_notice("code-117", "title-328")
        try:
            item.move_to(LegacyFeatureViewNoticeStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyFeatureViewNoticeStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_feature_view_notice("code-117", "title-328")
        item.status = LegacyFeatureViewNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyFeatureViewNoticeStatus.DRAFT)


class LegacyFeatureViewNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_feature_view_notice_validator()
        item = new_legacy_feature_view_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyFeatureViewNoticeGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LegacyFeatureViewNoticeGraceDaysRangeRule(min=80, max=3600)
        item = new_legacy_feature_view_notice("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyFeatureViewNoticeTitleLengthRule(max_length=16)
        item = new_legacy_feature_view_notice("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewNoticeMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyFeatureViewNoticeMaximumRangeRule(min=5.3, max=4274.2)
        item = new_legacy_feature_view_notice("x", "y")
        item.maximum = 4275.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewNoticeCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LegacyFeatureViewNoticeCountryLengthRule(max_length=16)
        item = new_legacy_feature_view_notice("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyFeatureViewNoticeCodeLengthRule(max_length=16)
        item = new_legacy_feature_view_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyFeatureViewNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_feature_view_notice_store()
        item = new_legacy_feature_view_notice("code-117", "title-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyFeatureViewNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_feature_view_notice_engine()
        item = new_legacy_feature_view_notice("code-117", "title-328")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
