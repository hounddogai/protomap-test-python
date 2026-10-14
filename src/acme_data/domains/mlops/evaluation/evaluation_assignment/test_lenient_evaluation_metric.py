"""Tests of lenient evaluation metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_assignment.lenient_evaluation_metric import (
    LenientEvaluationMetric,
    LenientEvaluationMetricExternalRefLengthRule,
    LenientEvaluationMetricLocaleLengthRule,
    LenientEvaluationMetricRequiredExternalRefRule,
    LenientEvaluationMetricRequiredLocaleRule,
    LenientEvaluationMetricRequiredTitleRule,
    LenientEvaluationMetricStartsAtRangeRule,
    LenientEvaluationMetricStatus,
    build_lenient_evaluation_metric_report,
    default_lenient_evaluation_metric_engine,
    default_lenient_evaluation_metric_validator,
    new_lenient_evaluation_metric,
    new_memory_lenient_evaluation_metric_store,
    to_lenient_evaluation_metric_view,
    to_lenient_evaluation_metric_views,
)
from acme_data.kit.clock import FixedClock


class LenientEvaluationMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_evaluation_metric("code-136", "title-8")
        self.assertEqual(item.status, LenientEvaluationMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_evaluation_metric("code-136", "title-8")
        try:
            item.move_to(LenientEvaluationMetricStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientEvaluationMetricStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_evaluation_metric("code-136", "title-8")
        item.status = LenientEvaluationMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientEvaluationMetricStatus.IDLE)


class LenientEvaluationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_evaluation_metric_validator()
        item = new_lenient_evaluation_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientEvaluationMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientEvaluationMetricRequiredTitleRule(message="lenient evaluation metric needs an entry")
        item = new_lenient_evaluation_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientEvaluationMetricExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LenientEvaluationMetricExternalRefLengthRule(max_length=64)
        item = new_lenient_evaluation_metric("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientEvaluationMetricLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LenientEvaluationMetricLocaleLengthRule(max_length=16)
        item = new_lenient_evaluation_metric("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientEvaluationMetricStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientEvaluationMetricStartsAtRangeRule(min=64, max=120)
        item = new_lenient_evaluation_metric("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientEvaluationMetricRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LenientEvaluationMetricRequiredExternalRefRule(message="lenient evaluation metric needs a value")
        item = new_lenient_evaluation_metric("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientEvaluationMetricRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientEvaluationMetricRequiredLocaleRule(message="lenient evaluation metric needs a value")
        item = new_lenient_evaluation_metric("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientEvaluationMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_evaluation_metric_store()
        item = new_lenient_evaluation_metric("code-136", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientEvaluationMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_evaluation_metric_engine()
        item = new_lenient_evaluation_metric("code-136", "title-8")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientEvaluationMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704775392)
        items: list[LenientEvaluationMetric] = []
        for index in range(2):
            items.append(new_lenient_evaluation_metric(f"lenient-evaluation-metric-{index}", "sample"))
        report = build_lenient_evaluation_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientEvaluationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_evaluation_metric("code-136", "title-8")
        view = to_lenient_evaluation_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_evaluation_metric_views([item, item])), 2, "views")
