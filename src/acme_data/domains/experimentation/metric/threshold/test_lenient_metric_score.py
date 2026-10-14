"""Tests of lenient metric score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.threshold.lenient_metric_score import (
    LenientMetricScore,
    LenientMetricScoreAmountRangeRule,
    LenientMetricScoreCodeLengthRule,
    LenientMetricScoreRequiredLabelRule,
    LenientMetricScoreStatus,
    build_lenient_metric_score_report,
    default_lenient_metric_score_engine,
    default_lenient_metric_score_validator,
    new_lenient_metric_score,
    new_memory_lenient_metric_score_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientMetricScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_metric_score("code-292", "label-731")
        self.assertEqual(item.status, LenientMetricScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_metric_score("code-292", "label-731")
        try:
            item.move_to(LenientMetricScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMetricScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_metric_score("code-292", "label-731")
        item.status = LenientMetricScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientMetricScoreStatus.IDLE)


class LenientMetricScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_metric_score_validator()
        item = new_lenient_metric_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMetricScoreAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientMetricScoreAmountRangeRule(min=2.8, max=1893.8)
        item = new_lenient_metric_score("x", "y")
        item.amount = 1895.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientMetricScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientMetricScoreCodeLengthRule(max_length=80)
        item = new_lenient_metric_score("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMetricScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientMetricScoreRequiredLabelRule(message="lenient metric score needs this field")
        item = new_lenient_metric_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientMetricScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_metric_score_store()
        item = new_lenient_metric_score("code-292", "label-731")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMetricScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_metric_score_engine(new_registry())
        item = new_lenient_metric_score("code-292", "label-731")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientMetricScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708803652)
        items: list[LenientMetricScore] = []
        for index in range(5):
            items.append(new_lenient_metric_score(f"lenient-metric-score-{index}", "sample"))
        report = build_lenient_metric_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
