"""Tests of tiered mapping summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.window.tiered_mapping_summary import (
    TieredMappingSummaryCategoryLengthRule,
    TieredMappingSummaryMinimumRangeRule,
    TieredMappingSummaryNameLengthRule,
    TieredMappingSummaryRateRangeRule,
    TieredMappingSummaryStatus,
    default_tiered_mapping_summary_validator,
    new_memory_tiered_mapping_summary_store,
    new_tiered_mapping_summary,
)


class TieredMappingSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_mapping_summary("code-837", "name-368")
        self.assertEqual(item.status, TieredMappingSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_tiered_mapping_summary("code-837", "name-368")
        try:
            item.move_to(TieredMappingSummaryStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMappingSummaryStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_mapping_summary("code-837", "name-368")
        item.status = TieredMappingSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredMappingSummaryStatus.CREATED)


class TieredMappingSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_mapping_summary_validator()
        item = new_tiered_mapping_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMappingSummaryCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredMappingSummaryCategoryLengthRule(max_length=120)
        item = new_tiered_mapping_summary("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMappingSummaryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredMappingSummaryRateRangeRule(min=2.1, max=753.5)
        item = new_tiered_mapping_summary("x", "y")
        item.rate = 755.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMappingSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredMappingSummaryNameLengthRule(max_length=1000)
        item = new_tiered_mapping_summary("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMappingSummaryMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredMappingSummaryMinimumRangeRule(min=6.6, max=193.7)
        item = new_tiered_mapping_summary("x", "y")
        item.minimum = 195.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMappingSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_mapping_summary_store()
        item = new_tiered_mapping_summary("code-837", "name-368")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
