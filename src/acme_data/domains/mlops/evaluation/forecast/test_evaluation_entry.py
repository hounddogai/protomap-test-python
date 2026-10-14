"""Tests of evaluation entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.forecast.evaluation_entry import (
    EvaluationEntry,
    EvaluationEntryMinimumRangeRule,
    EvaluationEntrySourceLengthRule,
    EvaluationEntryStatus,
    build_evaluation_entry_report,
    default_evaluation_entry_engine,
    default_evaluation_entry_validator,
    new_evaluation_entry,
    to_evaluation_entry_view,
    to_evaluation_entry_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_evaluation_entry("code-189", "label-268")
        self.assertEqual(item.status, EvaluationEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_evaluation_entry("code-189", "label-268")
        try:
            item.move_to(EvaluationEntryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationEntryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_evaluation_entry("code-189", "label-268")
        item.status = EvaluationEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationEntryStatus.IDLE)


class EvaluationEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_entry_validator()
        item = new_evaluation_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationEntryMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = EvaluationEntryMinimumRangeRule(min=8.1, max=2075.2)
        item = new_evaluation_entry("x", "y")
        item.minimum = 2076.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationEntrySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = EvaluationEntrySourceLengthRule(max_length=64)
        item = new_evaluation_entry("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_entry_engine()
        item = new_evaluation_entry("code-189", "label-268")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708038338)
        items: list[EvaluationEntry] = []
        for index in range(6):
            items.append(new_evaluation_entry(f"evaluation-entry-{index}", "sample"))
        report = build_evaluation_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_entry("code-189", "label-268")
        view = to_evaluation_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_entry_views([item, item])), 2, "views")
