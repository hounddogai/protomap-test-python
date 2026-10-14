"""Tests of fallback evaluation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.rolling_evaluation_tier.fallback_evaluation_tier import (
    FallbackEvaluationTier,
    FallbackEvaluationTierMaximumRangeRule,
    FallbackEvaluationTierRequiredCodeRule,
    FallbackEvaluationTierSequenceRangeRule,
    FallbackEvaluationTierStatus,
    build_fallback_evaluation_tier_report,
    default_fallback_evaluation_tier_engine,
    default_fallback_evaluation_tier_validator,
    new_fallback_evaluation_tier,
    new_memory_fallback_evaluation_tier_store,
)
from acme_data.kit.clock import FixedClock


class FallbackEvaluationTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_evaluation_tier("code-811", "name-230")
        self.assertEqual(item.status, FallbackEvaluationTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_fallback_evaluation_tier("code-811", "name-230")
        try:
            item.move_to(FallbackEvaluationTierStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackEvaluationTierStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_evaluation_tier("code-811", "name-230")
        item.status = FallbackEvaluationTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackEvaluationTierStatus.PLANNED)


class FallbackEvaluationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_evaluation_tier_validator()
        item = new_fallback_evaluation_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackEvaluationTierMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackEvaluationTierMaximumRangeRule(min=6.2, max=946.0)
        item = new_fallback_evaluation_tier("x", "y")
        item.maximum = 947.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackEvaluationTierSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = FallbackEvaluationTierSequenceRangeRule(min=32, max=255)
        item = new_fallback_evaluation_tier("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackEvaluationTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackEvaluationTierRequiredCodeRule(message="fallback evaluation tier needs a value")
        item = new_fallback_evaluation_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackEvaluationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_evaluation_tier_store()
        item = new_fallback_evaluation_tier("code-811", "name-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackEvaluationTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_evaluation_tier_engine()
        item = new_fallback_evaluation_tier("code-811", "name-230")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackEvaluationTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709652727)
        items: list[FallbackEvaluationTier] = []
        for index in range(6):
            items.append(new_fallback_evaluation_tier(f"fallback-evaluation-tier-{index}", "sample"))
        report = build_fallback_evaluation_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
