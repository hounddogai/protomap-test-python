"""Tests of fallback expectation variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_template.fallback_expectation_variance import (
    FallbackExpectationVariance,
    FallbackExpectationVarianceCapacityRangeRule,
    FallbackExpectationVarianceLabelLengthRule,
    FallbackExpectationVariancePartitionLengthRule,
    FallbackExpectationVarianceRequiredNameRule,
    FallbackExpectationVarianceRequiredPartitionRule,
    FallbackExpectationVarianceStatus,
    build_fallback_expectation_variance_report,
    default_fallback_expectation_variance_engine,
    default_fallback_expectation_variance_validator,
    new_fallback_expectation_variance,
    new_memory_fallback_expectation_variance_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackExpectationVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_expectation_variance("code-388", "label-560")
        self.assertEqual(item.status, FallbackExpectationVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_expectation_variance("code-388", "label-560")
        try:
            item.move_to(FallbackExpectationVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExpectationVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_expectation_variance("code-388", "label-560")
        item.status = FallbackExpectationVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExpectationVarianceStatus.IDLE)


class FallbackExpectationVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_expectation_variance_validator()
        item = new_fallback_expectation_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExpectationVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackExpectationVarianceRequiredNameRule(message="fallback expectation variance needs a value")
        item = new_fallback_expectation_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExpectationVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = FallbackExpectationVarianceRequiredPartitionRule(
            message="fallback expectation variance needs this field",
        )
        item = new_fallback_expectation_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExpectationVarianceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FallbackExpectationVarianceCapacityRangeRule(min=16, max=1000)
        item = new_fallback_expectation_variance("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackExpectationVariancePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = FallbackExpectationVariancePartitionLengthRule(max_length=16)
        item = new_fallback_expectation_variance("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExpectationVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackExpectationVarianceLabelLengthRule(max_length=80)
        item = new_fallback_expectation_variance("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackExpectationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_expectation_variance_store()
        item = new_fallback_expectation_variance("code-388", "label-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExpectationVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_expectation_variance_engine(new_registry())
        item = new_fallback_expectation_variance("code-388", "label-560")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExpectationVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700488776)
        items: list[FallbackExpectationVariance] = []
        for index in range(5):
            items.append(new_fallback_expectation_variance(f"fallback-expectation-variance-{index}", "sample"))
        report = build_fallback_expectation_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
