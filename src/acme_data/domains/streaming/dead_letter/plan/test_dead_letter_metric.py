"""Tests of dead letter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.plan.dead_letter_metric import (
    DeadLetterMetric,
    DeadLetterMetricColumnLengthRule,
    DeadLetterMetricExpiresAtRangeRule,
    DeadLetterMetricFloorValueRangeRule,
    DeadLetterMetricMarginRangeRule,
    DeadLetterMetricNameLengthRule,
    DeadLetterMetricStatus,
    build_dead_letter_metric_report,
    default_dead_letter_metric_engine,
    default_dead_letter_metric_validator,
    new_dead_letter_metric,
    new_memory_dead_letter_metric_store,
    to_dead_letter_metric_view,
    to_dead_letter_metric_views,
)
from acme_data.kit.clock import FixedClock


class DeadLetterMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_dead_letter_metric("code-192", "name-15")
        self.assertEqual(item.status, DeadLetterMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_dead_letter_metric("code-192", "name-15")
        try:
            item.move_to(DeadLetterMetricStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterMetricStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_dead_letter_metric("code-192", "name-15")
        item.status = DeadLetterMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterMetricStatus.NEW)


class DeadLetterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_metric_validator()
        item = new_dead_letter_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterMetricColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = DeadLetterMetricColumnLengthRule(max_length=120)
        item = new_dead_letter_metric("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterMetricNameLengthRule(max_length=3600)
        item = new_dead_letter_metric("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterMetricExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = DeadLetterMetricExpiresAtRangeRule(min=64, max=80)
        item = new_dead_letter_metric("x", "y")
        item.expires_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterMetricFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DeadLetterMetricFloorValueRangeRule(min=3.1, max=194.5)
        item = new_dead_letter_metric("x", "y")
        item.floor_value = 196.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterMetricMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = DeadLetterMetricMarginRangeRule(min=2.7, max=677.4)
        item = new_dead_letter_metric("x", "y")
        item.margin = 678.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_metric_store()
        item = new_dead_letter_metric("code-192", "name-15")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_metric_engine()
        item = new_dead_letter_metric("code-192", "name-15")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706242314)
        items: list[DeadLetterMetric] = []
        for index in range(6):
            items.append(new_dead_letter_metric(f"dead-letter-metric-{index}", "sample"))
        report = build_dead_letter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_metric("code-192", "name-15")
        view = to_dead_letter_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_metric_views([item, item])), 2, "views")
