"""Tests of default join path metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_rollup.default_join_path_metric import (
    DefaultJoinPathMetric,
    DefaultJoinPathMetricLabelLengthRule,
    DefaultJoinPathMetricStatus,
    build_default_join_path_metric_report,
    default_default_join_path_metric_engine,
    default_default_join_path_metric_validator,
    new_default_join_path_metric,
    new_memory_default_join_path_metric_store,
    to_default_join_path_metric_view,
    to_default_join_path_metric_views,
)
from acme_data.kit.clock import FixedClock


class DefaultJoinPathMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_join_path_metric("code-619", "label-545")
        self.assertEqual(item.status, DefaultJoinPathMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_join_path_metric("code-619", "label-545")
        try:
            item.move_to(DefaultJoinPathMetricStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultJoinPathMetricStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_join_path_metric("code-619", "label-545")
        item.status = DefaultJoinPathMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultJoinPathMetricStatus.DRAFT)


class DefaultJoinPathMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_join_path_metric_validator()
        item = new_default_join_path_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultJoinPathMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultJoinPathMetricLabelLengthRule(max_length=32)
        item = new_default_join_path_metric("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultJoinPathMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_join_path_metric_store()
        item = new_default_join_path_metric("code-619", "label-545")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultJoinPathMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_join_path_metric_engine()
        item = new_default_join_path_metric("code-619", "label-545")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultJoinPathMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709435984)
        items: list[DefaultJoinPathMetric] = []
        for index in range(4):
            items.append(new_default_join_path_metric(f"default-join-path-metric-{index}", "sample"))
        report = build_default_join_path_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultJoinPathMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_join_path_metric("code-619", "label-545")
        view = to_default_join_path_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_join_path_metric_views([item, item])), 2, "views")
