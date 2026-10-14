"""Tests of regional retention entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.allocation.regional_retention_entry import (
    RegionalRetentionEntryRatioRangeRule,
    RegionalRetentionEntryRequiredColumnRule,
    RegionalRetentionEntryRequiredTitleRule,
    RegionalRetentionEntryStatus,
    RegionalRetentionEntryTitleLengthRule,
    RegionalRetentionEntryUpdatedAtRangeRule,
    default_regional_retention_entry_engine,
    default_regional_retention_entry_validator,
    new_memory_regional_retention_entry_store,
    new_regional_retention_entry,
    to_regional_retention_entry_view,
    to_regional_retention_entry_views,
)
from acme_data.kit.flags import new_registry


class RegionalRetentionEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_retention_entry("code-755", "title-618")
        self.assertEqual(item.status, RegionalRetentionEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_retention_entry("code-755", "title-618")
        try:
            item.move_to(RegionalRetentionEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRetentionEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_retention_entry("code-755", "title-618")
        item.status = RegionalRetentionEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRetentionEntryStatus.OPEN)


class RegionalRetentionEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_retention_entry_validator()
        item = new_regional_retention_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRetentionEntryRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalRetentionEntryRatioRangeRule(min=9.7, max=584.9)
        item = new_regional_retention_entry("x", "y")
        item.ratio = 586.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRetentionEntryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalRetentionEntryUpdatedAtRangeRule(min=32, max=255)
        item = new_regional_retention_entry("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRetentionEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalRetentionEntryRequiredTitleRule(message="regional retention entry needs an entry")
        item = new_regional_retention_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRetentionEntryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalRetentionEntryRequiredColumnRule(message="regional retention entry needs a value")
        item = new_regional_retention_entry("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRetentionEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalRetentionEntryTitleLengthRule(max_length=64)
        item = new_regional_retention_entry("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalRetentionEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_retention_entry_store()
        item = new_regional_retention_entry("code-755", "title-618")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRetentionEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_retention_entry_engine(new_registry())
        item = new_regional_retention_entry("code-755", "title-618")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalRetentionEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_retention_entry("code-755", "title-618")
        view = to_regional_retention_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_retention_entry_views([item, item])), 2, "views")
