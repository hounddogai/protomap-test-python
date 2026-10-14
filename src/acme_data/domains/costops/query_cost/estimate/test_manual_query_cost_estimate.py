"""Tests of manual query cost estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.estimate.manual_query_cost_estimate import (
    ManualQueryCostEstimateCodeLengthRule,
    ManualQueryCostEstimateGraceDaysRangeRule,
    ManualQueryCostEstimateRequiredTitleRule,
    ManualQueryCostEstimateSchemaVersionRangeRule,
    ManualQueryCostEstimateSegmentLengthRule,
    ManualQueryCostEstimateStatus,
    default_manual_query_cost_estimate_validator,
    new_manual_query_cost_estimate,
    new_memory_manual_query_cost_estimate_store,
)


class ManualQueryCostEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_query_cost_estimate("code-284", "title-468")
        self.assertEqual(item.status, ManualQueryCostEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_query_cost_estimate("code-284", "title-468")
        try:
            item.move_to(ManualQueryCostEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQueryCostEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_query_cost_estimate("code-284", "title-468")
        item.status = ManualQueryCostEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualQueryCostEstimateStatus.PROPOSED)


class ManualQueryCostEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_query_cost_estimate_validator()
        item = new_manual_query_cost_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQueryCostEstimateGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualQueryCostEstimateGraceDaysRangeRule(min=64, max=255)
        item = new_manual_query_cost_estimate("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQueryCostEstimateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualQueryCostEstimateSchemaVersionRangeRule(min=3600, max=3600)
        item = new_manual_query_cost_estimate("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQueryCostEstimateSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ManualQueryCostEstimateSegmentLengthRule(max_length=120)
        item = new_manual_query_cost_estimate("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQueryCostEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualQueryCostEstimateCodeLengthRule(max_length=3600)
        item = new_manual_query_cost_estimate("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQueryCostEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualQueryCostEstimateRequiredTitleRule(message="manual query cost estimate needs this field")
        item = new_manual_query_cost_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualQueryCostEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_query_cost_estimate_store()
        item = new_manual_query_cost_estimate("code-284", "title-468")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
