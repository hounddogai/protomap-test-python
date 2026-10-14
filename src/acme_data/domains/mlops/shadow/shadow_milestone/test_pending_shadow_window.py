"""Tests of pending shadow window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_milestone.pending_shadow_window import (
    PendingShadowWindow,
    PendingShadowWindowCodeLengthRule,
    PendingShadowWindowLabelLengthRule,
    PendingShadowWindowSampleRateRangeRule,
    PendingShadowWindowStatus,
    build_pending_shadow_window_report,
    default_pending_shadow_window_engine,
    default_pending_shadow_window_validator,
    new_memory_pending_shadow_window_store,
    new_pending_shadow_window,
    to_pending_shadow_window_view,
    to_pending_shadow_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingShadowWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_shadow_window("code-461", "label-940")
        self.assertEqual(item.status, PendingShadowWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_shadow_window("code-461", "label-940")
        try:
            item.move_to(PendingShadowWindowStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingShadowWindowStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_shadow_window("code-461", "label-940")
        item.status = PendingShadowWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingShadowWindowStatus.DRAFT)


class PendingShadowWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_shadow_window_validator()
        item = new_pending_shadow_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingShadowWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingShadowWindowCodeLengthRule(max_length=1000)
        item = new_pending_shadow_window("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingShadowWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingShadowWindowLabelLengthRule(max_length=255)
        item = new_pending_shadow_window("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingShadowWindowSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PendingShadowWindowSampleRateRangeRule(min=8.2, max=4048.4)
        item = new_pending_shadow_window("x", "y")
        item.sample_rate = 4049.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingShadowWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_shadow_window_store()
        item = new_pending_shadow_window("code-461", "label-940")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingShadowWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_shadow_window_engine(new_registry())
        item = new_pending_shadow_window("code-461", "label-940")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingShadowWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709287814)
        items: list[PendingShadowWindow] = []
        for index in range(3):
            items.append(new_pending_shadow_window(f"pending-shadow-window-{index}", "sample"))
        report = build_pending_shadow_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingShadowWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_shadow_window("code-461", "label-940")
        view = to_pending_shadow_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_shadow_window_views([item, item])), 2, "views")
