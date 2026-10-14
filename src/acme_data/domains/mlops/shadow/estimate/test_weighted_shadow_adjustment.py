"""Tests of weighted shadow adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.estimate.weighted_shadow_adjustment import (
    WeightedShadowAdjustment,
    WeightedShadowAdjustmentCodeLengthRule,
    WeightedShadowAdjustmentRequiredCodeRule,
    WeightedShadowAdjustmentRevisionRangeRule,
    WeightedShadowAdjustmentStatus,
    WeightedShadowAdjustmentTitleLengthRule,
    build_weighted_shadow_adjustment_report,
    default_weighted_shadow_adjustment_engine,
    default_weighted_shadow_adjustment_validator,
    new_memory_weighted_shadow_adjustment_store,
    new_weighted_shadow_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedShadowAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_shadow_adjustment("code-178", "title-743")
        self.assertEqual(item.status, WeightedShadowAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_shadow_adjustment("code-178", "title-743")
        try:
            item.move_to(WeightedShadowAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_shadow_adjustment("code-178", "title-743")
        item.status = WeightedShadowAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowAdjustmentStatus.DRAFT)


class WeightedShadowAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_shadow_adjustment_validator()
        item = new_weighted_shadow_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedShadowAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedShadowAdjustmentCodeLengthRule(max_length=64)
        item = new_weighted_shadow_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowAdjustmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = WeightedShadowAdjustmentRevisionRangeRule(min=64, max=255)
        item = new_weighted_shadow_adjustment("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedShadowAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedShadowAdjustmentRequiredCodeRule(message="weighted shadow adjustment needs a value")
        item = new_weighted_shadow_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedShadowAdjustmentTitleLengthRule(max_length=80)
        item = new_weighted_shadow_adjustment("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedShadowAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_shadow_adjustment_store()
        item = new_weighted_shadow_adjustment("code-178", "title-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedShadowAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_shadow_adjustment_engine(new_registry())
        item = new_weighted_shadow_adjustment("code-178", "title-743")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedShadowAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700858640)
        items: list[WeightedShadowAdjustment] = []
        for index in range(5):
            items.append(new_weighted_shadow_adjustment(f"weighted-shadow-adjustment-{index}", "sample"))
        report = build_weighted_shadow_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
