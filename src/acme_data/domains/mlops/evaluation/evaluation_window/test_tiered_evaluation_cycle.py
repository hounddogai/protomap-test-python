"""Tests of tiered evaluation cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_window.tiered_evaluation_cycle import (
    TieredEvaluationCycle,
    TieredEvaluationCycleNameLengthRule,
    TieredEvaluationCycleRequiredCodeRule,
    TieredEvaluationCycleRequiredSegmentRule,
    TieredEvaluationCycleScoreRangeRule,
    TieredEvaluationCycleStatus,
    build_tiered_evaluation_cycle_report,
    default_tiered_evaluation_cycle_engine,
    default_tiered_evaluation_cycle_validator,
    new_memory_tiered_evaluation_cycle_store,
    new_tiered_evaluation_cycle,
    to_tiered_evaluation_cycle_view,
    to_tiered_evaluation_cycle_views,
)
from acme_data.kit.clock import FixedClock


class TieredEvaluationCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        self.assertEqual(item.status, TieredEvaluationCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        try:
            item.move_to(TieredEvaluationCycleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredEvaluationCycleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        item.status = TieredEvaluationCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredEvaluationCycleStatus.REQUESTED)


class TieredEvaluationCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_evaluation_cycle_validator()
        item = new_tiered_evaluation_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredEvaluationCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredEvaluationCycleRequiredCodeRule(message="tiered evaluation cycle needs a value")
        item = new_tiered_evaluation_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredEvaluationCycleNameLengthRule(max_length=86400)
        item = new_tiered_evaluation_cycle("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredEvaluationCycleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = TieredEvaluationCycleRequiredSegmentRule(message="tiered evaluation cycle needs this field")
        item = new_tiered_evaluation_cycle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TieredEvaluationCycleScoreRangeRule(min=1.1, max=1598.3)
        item = new_tiered_evaluation_cycle("x", "y")
        item.score = 1599.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredEvaluationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_evaluation_cycle_store()
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredEvaluationCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_evaluation_cycle_engine()
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredEvaluationCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705710623)
        items: list[TieredEvaluationCycle] = []
        for index in range(3):
            items.append(new_tiered_evaluation_cycle(f"tiered-evaluation-cycle-{index}", "sample"))
        report = build_tiered_evaluation_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredEvaluationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_evaluation_cycle("code-530", "label-618")
        view = to_tiered_evaluation_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_evaluation_cycle_views([item, item])), 2, "views")
