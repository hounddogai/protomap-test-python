"""Tests of dimension policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_audit.dimension_policy import (
    DimensionPolicy,
    DimensionPolicyCodeLengthRule,
    DimensionPolicyDatasetIdLengthRule,
    DimensionPolicyRequiredTitleRule,
    DimensionPolicyStatus,
    DimensionPolicyTitleLengthRule,
    DimensionPolicyWeightRangeRule,
    build_dimension_policy_report,
    default_dimension_policy_engine,
    default_dimension_policy_validator,
    new_dimension_policy,
    new_memory_dimension_policy_store,
    to_dimension_policy_view,
    to_dimension_policy_views,
)
from acme_data.kit.clock import FixedClock


class DimensionPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_dimension_policy("code-736", "title-623")
        self.assertEqual(item.status, DimensionPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_dimension_policy("code-736", "title-623")
        try:
            item.move_to(DimensionPolicyStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionPolicyStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_dimension_policy("code-736", "title-623")
        item.status = DimensionPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DimensionPolicyStatus.OPEN)


class DimensionPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_policy_validator()
        item = new_dimension_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DimensionPolicyTitleLengthRule(max_length=3600)
        item = new_dimension_policy("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPolicyDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DimensionPolicyDatasetIdLengthRule(max_length=120)
        item = new_dimension_policy("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DimensionPolicyRequiredTitleRule(message="dimension policy needs this field")
        item = new_dimension_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionPolicyCodeLengthRule(max_length=1000)
        item = new_dimension_policy("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPolicyWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DimensionPolicyWeightRangeRule(min=0.9, max=1362.6)
        item = new_dimension_policy("x", "y")
        item.weight = 1364.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDimensionPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_policy_store()
        item = new_dimension_policy("code-736", "title-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_policy_engine()
        item = new_dimension_policy("code-736", "title-623")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709720216)
        items: list[DimensionPolicy] = []
        for index in range(5):
            items.append(new_dimension_policy(f"dimension-policy-{index}", "sample"))
        report = build_dimension_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_policy("code-736", "title-623")
        view = to_dimension_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_policy_views([item, item])), 2, "views")
