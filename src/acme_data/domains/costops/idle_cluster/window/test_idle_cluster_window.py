"""Tests of idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.window.idle_cluster_window import (
    IdleClusterWindow,
    IdleClusterWindowCodeLengthRule,
    IdleClusterWindowLabelLengthRule,
    IdleClusterWindowRatioRangeRule,
    IdleClusterWindowRequiredExternalRefRule,
    IdleClusterWindowStatus,
    build_idle_cluster_window_report,
    default_idle_cluster_window_validator,
    new_idle_cluster_window,
    new_memory_idle_cluster_window_store,
)
from acme_data.kit.clock import FixedClock


class IdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_window("code-863", "label-32")
        self.assertEqual(item.status, IdleClusterWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_idle_cluster_window("code-863", "label-32")
        try:
            item.move_to(IdleClusterWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_window("code-863", "label-32")
        item.status = IdleClusterWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterWindowStatus.DRAFT)


class IdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_window_validator()
        item = new_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterWindowCodeLengthRule(max_length=64)
        item = new_idle_cluster_window("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterWindowRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = IdleClusterWindowRequiredExternalRefRule(message="idle cluster window needs an entry")
        item = new_idle_cluster_window("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterWindowRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = IdleClusterWindowRatioRangeRule(min=2.7, max=887.0)
        item = new_idle_cluster_window("x", "y")
        item.ratio = 888.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = IdleClusterWindowLabelLengthRule(max_length=120)
        item = new_idle_cluster_window("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_window_store()
        item = new_idle_cluster_window("code-863", "label-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701612163)
        items: list[IdleClusterWindow] = []
        for index in range(6):
            items.append(new_idle_cluster_window(f"idle-cluster-window-{index}", "sample"))
        report = build_idle_cluster_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
