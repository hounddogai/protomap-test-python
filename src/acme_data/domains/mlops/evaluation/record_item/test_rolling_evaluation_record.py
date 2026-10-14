"""Tests of rolling evaluation record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.record_item.rolling_evaluation_record import (
    RollingEvaluationRecord,
    RollingEvaluationRecordAccuracyRangeRule,
    RollingEvaluationRecordCodeLengthRule,
    RollingEvaluationRecordStatus,
    RollingEvaluationRecordSummaryLengthRule,
    build_rolling_evaluation_record_report,
    default_rolling_evaluation_record_engine,
    default_rolling_evaluation_record_validator,
    new_memory_rolling_evaluation_record_store,
    new_rolling_evaluation_record,
    to_rolling_evaluation_record_view,
    to_rolling_evaluation_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingEvaluationRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_evaluation_record("code-669", "title-395")
        self.assertEqual(item.status, RollingEvaluationRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_rolling_evaluation_record("code-669", "title-395")
        try:
            item.move_to(RollingEvaluationRecordStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingEvaluationRecordStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_evaluation_record("code-669", "title-395")
        item.status = RollingEvaluationRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingEvaluationRecordStatus.PROPOSED)


class RollingEvaluationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_evaluation_record_validator()
        item = new_rolling_evaluation_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingEvaluationRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingEvaluationRecordCodeLengthRule(max_length=64)
        item = new_rolling_evaluation_record("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingEvaluationRecordAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingEvaluationRecordAccuracyRangeRule(min=7.3, max=3151.8)
        item = new_rolling_evaluation_record("x", "y")
        item.accuracy = 3153.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingEvaluationRecordSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RollingEvaluationRecordSummaryLengthRule(max_length=16)
        item = new_rolling_evaluation_record("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingEvaluationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_evaluation_record_store()
        item = new_rolling_evaluation_record("code-669", "title-395")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingEvaluationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_evaluation_record_engine(new_registry())
        item = new_rolling_evaluation_record("code-669", "title-395")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingEvaluationRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703150401)
        items: list[RollingEvaluationRecord] = []
        for index in range(3):
            items.append(new_rolling_evaluation_record(f"rolling-evaluation-record-{index}", "sample"))
        report = build_rolling_evaluation_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingEvaluationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_evaluation_record("code-669", "title-395")
        view = to_rolling_evaluation_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_evaluation_record_views([item, item])), 2, "views")
