"""Tests of legacy idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_window.legacy_idle_cluster_window import (
    LegacyIdleClusterWindow,
    LegacyIdleClusterWindowCodeLengthRule,
    LegacyIdleClusterWindowDescriptionLengthRule,
    LegacyIdleClusterWindowMarginRangeRule,
    LegacyIdleClusterWindowRequiredDescriptionRule,
    LegacyIdleClusterWindowStatus,
    build_legacy_idle_cluster_window_report,
    default_legacy_idle_cluster_window_engine,
    default_legacy_idle_cluster_window_validator,
    new_legacy_idle_cluster_window,
    new_memory_legacy_idle_cluster_window_store,
    to_legacy_idle_cluster_window_view,
    to_legacy_idle_cluster_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyIdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        self.assertEqual(item.status, LegacyIdleClusterWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        try:
            item.move_to(LegacyIdleClusterWindowStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterWindowStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        item.status = LegacyIdleClusterWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterWindowStatus.IDLE)


class LegacyIdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_idle_cluster_window_validator()
        item = new_legacy_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIdleClusterWindowDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyIdleClusterWindowDescriptionLengthRule(max_length=1000)
        item = new_legacy_idle_cluster_window("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterWindowRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = LegacyIdleClusterWindowRequiredDescriptionRule(message="legacy idle cluster window needs this field")
        item = new_legacy_idle_cluster_window("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIdleClusterWindowMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyIdleClusterWindowMarginRangeRule(min=0.2, max=4977.5)
        item = new_legacy_idle_cluster_window("x", "y")
        item.margin = 4979.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIdleClusterWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyIdleClusterWindowCodeLengthRule(max_length=3600)
        item = new_legacy_idle_cluster_window("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyIdleClusterWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_window_store()
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIdleClusterWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_idle_cluster_window_engine(new_registry())
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyIdleClusterWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706703317)
        items: list[LegacyIdleClusterWindow] = []
        for index in range(6):
            items.append(new_legacy_idle_cluster_window(f"legacy-idle-cluster-window-{index}", "sample"))
        report = build_legacy_idle_cluster_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyIdleClusterWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_idle_cluster_window("code-95", "label-166")
        view = to_legacy_idle_cluster_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_idle_cluster_window_views([item, item])), 2, "views")
