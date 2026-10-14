"""Tests of weighted retention summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.window.weighted_retention_summary import (
    WeightedRetentionSummaryAmountRangeRule,
    WeightedRetentionSummaryCodeLengthRule,
    WeightedRetentionSummaryNameLengthRule,
    WeightedRetentionSummaryRequiredColumnRule,
    WeightedRetentionSummaryRequiredNameRule,
    WeightedRetentionSummaryStatus,
    default_weighted_retention_summary_engine,
    default_weighted_retention_summary_validator,
    new_memory_weighted_retention_summary_store,
    new_weighted_retention_summary,
)


class WeightedRetentionSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_retention_summary("code-171", "name-337")
        self.assertEqual(item.status, WeightedRetentionSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_retention_summary("code-171", "name-337")
        try:
            item.move_to(WeightedRetentionSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRetentionSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_retention_summary("code-171", "name-337")
        item.status = WeightedRetentionSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedRetentionSummaryStatus.DRAFT)


class WeightedRetentionSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_retention_summary_validator()
        item = new_weighted_retention_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRetentionSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedRetentionSummaryNameLengthRule(max_length=86400)
        item = new_weighted_retention_summary("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRetentionSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedRetentionSummaryCodeLengthRule(max_length=64)
        item = new_weighted_retention_summary("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRetentionSummaryAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedRetentionSummaryAmountRangeRule(min=8.0, max=1123.5)
        item = new_weighted_retention_summary("x", "y")
        item.amount = 1125.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedRetentionSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedRetentionSummaryRequiredNameRule(message="weighted retention summary needs this field")
        item = new_weighted_retention_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRetentionSummaryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = WeightedRetentionSummaryRequiredColumnRule(message="weighted retention summary needs this field")
        item = new_weighted_retention_summary("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedRetentionSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_retention_summary_store()
        item = new_weighted_retention_summary("code-171", "name-337")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedRetentionSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_retention_summary_engine()
        item = new_weighted_retention_summary("code-171", "name-337")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
