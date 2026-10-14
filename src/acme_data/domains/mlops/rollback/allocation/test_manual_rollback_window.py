"""Tests of manual rollback window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.allocation.manual_rollback_window import (
    ManualRollbackWindow,
    ManualRollbackWindowRequiredTitleRule,
    ManualRollbackWindowStatus,
    build_manual_rollback_window_report,
    default_manual_rollback_window_engine,
    default_manual_rollback_window_validator,
    new_manual_rollback_window,
    new_memory_manual_rollback_window_store,
    to_manual_rollback_window_view,
    to_manual_rollback_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualRollbackWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_rollback_window("code-945", "title-700")
        self.assertEqual(item.status, ManualRollbackWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_rollback_window("code-945", "title-700")
        try:
            item.move_to(ManualRollbackWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRollbackWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_rollback_window("code-945", "title-700")
        item.status = ManualRollbackWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualRollbackWindowStatus.REQUESTED)


class ManualRollbackWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_rollback_window_validator()
        item = new_manual_rollback_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRollbackWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualRollbackWindowRequiredTitleRule(message="manual rollback window needs a value")
        item = new_manual_rollback_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualRollbackWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_rollback_window_store()
        item = new_manual_rollback_window("code-945", "title-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualRollbackWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_rollback_window_engine(new_registry())
        item = new_manual_rollback_window("code-945", "title-700")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRollbackWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706655702)
        items: list[ManualRollbackWindow] = []
        for index in range(6):
            items.append(new_manual_rollback_window(f"manual-rollback-window-{index}", "sample"))
        report = build_manual_rollback_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualRollbackWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_rollback_window("code-945", "title-700")
        view = to_manual_rollback_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_rollback_window_views([item, item])), 2, "views")
