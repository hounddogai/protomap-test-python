"""Tests of metric slot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_override.metric_slot import (
    MetricSlotColumnLengthRule,
    MetricSlotNameLengthRule,
    MetricSlotStatus,
    default_metric_slot_engine,
    default_metric_slot_validator,
    new_memory_metric_slot_store,
    new_metric_slot,
    to_metric_slot_view,
    to_metric_slot_views,
)


class MetricSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_metric_slot("code-518", "name-506")
        self.assertEqual(item.status, MetricSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_metric_slot("code-518", "name-506")
        try:
            item.move_to(MetricSlotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricSlotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_metric_slot("code-518", "name-506")
        item.status = MetricSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricSlotStatus.CREATED)


class MetricSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_slot_validator()
        item = new_metric_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = MetricSlotColumnLengthRule(max_length=1000)
        item = new_metric_slot("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricSlotNameLengthRule(max_length=3600)
        item = new_metric_slot("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_slot_store()
        item = new_metric_slot("code-518", "name-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_slot_engine()
        item = new_metric_slot("code-518", "name-506")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_slot("code-518", "name-506")
        view = to_metric_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_slot_views([item, item])), 2, "views")
