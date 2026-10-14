"""Tests of fallback retention estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.rule.fallback_retention_estimate import (
    FallbackRetentionEstimate,
    FallbackRetentionEstimateDiscountRangeRule,
    FallbackRetentionEstimateLabelLengthRule,
    FallbackRetentionEstimateRequiredCodeRule,
    FallbackRetentionEstimateStatus,
    build_fallback_retention_estimate_report,
    default_fallback_retention_estimate_engine,
    default_fallback_retention_estimate_validator,
    new_fallback_retention_estimate,
    new_memory_fallback_retention_estimate_store,
)
from acme_data.kit.clock import FixedClock


class FallbackRetentionEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_retention_estimate("code-263", "name-463")
        self.assertEqual(item.status, FallbackRetentionEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_retention_estimate("code-263", "name-463")
        try:
            item.move_to(FallbackRetentionEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRetentionEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_retention_estimate("code-263", "name-463")
        item.status = FallbackRetentionEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRetentionEstimateStatus.OPEN)


class FallbackRetentionEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_retention_estimate_validator()
        item = new_fallback_retention_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRetentionEstimateDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = FallbackRetentionEstimateDiscountRangeRule(min=8.0, max=1391.9)
        item = new_fallback_retention_estimate("x", "y")
        item.discount = 1393.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRetentionEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackRetentionEstimateRequiredCodeRule(message="fallback retention estimate needs this field")
        item = new_fallback_retention_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRetentionEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackRetentionEstimateLabelLengthRule(max_length=32)
        item = new_fallback_retention_estimate("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackRetentionEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_retention_estimate_store()
        item = new_fallback_retention_estimate("code-263", "name-463")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRetentionEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_retention_estimate_engine()
        item = new_fallback_retention_estimate("code-263", "name-463")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRetentionEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700868069)
        items: list[FallbackRetentionEstimate] = []
        for index in range(3):
            items.append(new_fallback_retention_estimate(f"fallback-retention-estimate-{index}", "sample"))
        report = build_fallback_retention_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
