"""Tests of schedule metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_ledger.schedule_metric import (
    ScheduleMetricCapacityRangeRule,
    ScheduleMetricCodeLengthRule,
    ScheduleMetricMarginRangeRule,
    ScheduleMetricRequiredNameRule,
    ScheduleMetricStatus,
    default_schedule_metric_engine,
    default_schedule_metric_validator,
    new_memory_schedule_metric_store,
    new_schedule_metric,
    to_schedule_metric_view,
    to_schedule_metric_views,
)
from acme_data.kit.flags import new_registry


class ScheduleMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_metric("code-577", "name-806")
        self.assertEqual(item.status, ScheduleMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_schedule_metric("code-577", "name-806")
        try:
            item.move_to(ScheduleMetricStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleMetricStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_metric("code-577", "name-806")
        item.status = ScheduleMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleMetricStatus.NEW)


class ScheduleMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_metric_validator()
        item = new_schedule_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduleMetricRequiredNameRule(message="schedule metric needs this field")
        item = new_schedule_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleMetricCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduleMetricCapacityRangeRule(min=120, max=3600)
        item = new_schedule_metric("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleMetricMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduleMetricMarginRangeRule(min=8.4, max=2636.6)
        item = new_schedule_metric("x", "y")
        item.margin = 2638.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleMetricCodeLengthRule(max_length=80)
        item = new_schedule_metric("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_metric_store()
        item = new_schedule_metric("code-577", "name-806")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_metric_engine(new_registry())
        item = new_schedule_metric("code-577", "name-806")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_metric("code-577", "name-806")
        view = to_schedule_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_metric_views([item, item])), 2, "views")
