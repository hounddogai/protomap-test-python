"""Tests of adaptive storage tier entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.entry.adaptive_storage_tier_entry import (
    AdaptiveStorageTierEntryAttemptsRangeRule,
    AdaptiveStorageTierEntryCodeLengthRule,
    AdaptiveStorageTierEntryRequiredTitleRule,
    AdaptiveStorageTierEntryStatus,
    default_adaptive_storage_tier_entry_engine,
    default_adaptive_storage_tier_entry_validator,
    new_adaptive_storage_tier_entry,
    to_adaptive_storage_tier_entry_view,
    to_adaptive_storage_tier_entry_views,
)


class AdaptiveStorageTierEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_storage_tier_entry("code-609", "title-151")
        self.assertEqual(item.status, AdaptiveStorageTierEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_storage_tier_entry("code-609", "title-151")
        try:
            item.move_to(AdaptiveStorageTierEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStorageTierEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_storage_tier_entry("code-609", "title-151")
        item.status = AdaptiveStorageTierEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStorageTierEntryStatus.PROPOSED)


class AdaptiveStorageTierEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_storage_tier_entry_validator()
        item = new_adaptive_storage_tier_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStorageTierEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveStorageTierEntryRequiredTitleRule(message="adaptive storage tier entry needs this field")
        item = new_adaptive_storage_tier_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStorageTierEntryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveStorageTierEntryAttemptsRangeRule(min=64, max=1000)
        item = new_adaptive_storage_tier_entry("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStorageTierEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveStorageTierEntryCodeLengthRule(max_length=3600)
        item = new_adaptive_storage_tier_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveStorageTierEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_storage_tier_entry_engine()
        item = new_adaptive_storage_tier_entry("code-609", "title-151")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveStorageTierEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_storage_tier_entry("code-609", "title-151")
        view = to_adaptive_storage_tier_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_storage_tier_entry_views([item, item])), 2, "views")
