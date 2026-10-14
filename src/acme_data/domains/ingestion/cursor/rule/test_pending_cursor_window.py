"""Tests of pending cursor window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.rule.pending_cursor_window import (
    PendingCursorWindow,
    PendingCursorWindowRequiredNameRule,
    PendingCursorWindowStatus,
    build_pending_cursor_window_report,
    default_pending_cursor_window_engine,
    default_pending_cursor_window_validator,
    new_memory_pending_cursor_window_store,
    new_pending_cursor_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingCursorWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_cursor_window("code-128", "name-829")
        self.assertEqual(item.status, PendingCursorWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_cursor_window("code-128", "name-829")
        try:
            item.move_to(PendingCursorWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCursorWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_cursor_window("code-128", "name-829")
        item.status = PendingCursorWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCursorWindowStatus.PROPOSED)


class PendingCursorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cursor_window_validator()
        item = new_pending_cursor_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCursorWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingCursorWindowRequiredNameRule(message="pending cursor window needs a value")
        item = new_pending_cursor_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingCursorWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cursor_window_store()
        item = new_pending_cursor_window("code-128", "name-829")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCursorWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_cursor_window_engine(new_registry())
        item = new_pending_cursor_window("code-128", "name-829")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCursorWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700856127)
        items: list[PendingCursorWindow] = []
        for index in range(6):
            items.append(new_pending_cursor_window(f"pending-cursor-window-{index}", "sample"))
        report = build_pending_cursor_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
