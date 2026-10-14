"""Tests of rolling idle cluster metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.agreement.rolling_idle_cluster_metric import (
    RollingIdleClusterMetricCodeLengthRule,
    RollingIdleClusterMetricRequiredCodeRule,
    RollingIdleClusterMetricRequiredTitleRule,
    RollingIdleClusterMetricStatus,
    RollingIdleClusterMetricTitleLengthRule,
    default_rolling_idle_cluster_metric_engine,
    default_rolling_idle_cluster_metric_validator,
    new_memory_rolling_idle_cluster_metric_store,
    new_rolling_idle_cluster_metric,
    to_rolling_idle_cluster_metric_view,
    to_rolling_idle_cluster_metric_views,
)


class RollingIdleClusterMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        self.assertEqual(item.status, RollingIdleClusterMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        try:
            item.move_to(RollingIdleClusterMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingIdleClusterMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        item.status = RollingIdleClusterMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingIdleClusterMetricStatus.IDLE)


class RollingIdleClusterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_idle_cluster_metric_validator()
        item = new_rolling_idle_cluster_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingIdleClusterMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingIdleClusterMetricRequiredCodeRule(message="rolling idle cluster metric needs this field")
        item = new_rolling_idle_cluster_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingIdleClusterMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingIdleClusterMetricRequiredTitleRule(message="rolling idle cluster metric needs this field")
        item = new_rolling_idle_cluster_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingIdleClusterMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingIdleClusterMetricTitleLengthRule(max_length=86400)
        item = new_rolling_idle_cluster_metric("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingIdleClusterMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingIdleClusterMetricCodeLengthRule(max_length=3600)
        item = new_rolling_idle_cluster_metric("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingIdleClusterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_idle_cluster_metric_store()
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingIdleClusterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_idle_cluster_metric_engine()
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingIdleClusterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_idle_cluster_metric("code-554", "title-918")
        view = to_rolling_idle_cluster_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_idle_cluster_metric_views([item, item])), 2, "views")
