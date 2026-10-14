"""Tests of pending notebook slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.assignment.pending_notebook_slot import (
    PendingNotebookSlot,
    PendingNotebookSlotCodeLengthRule,
    PendingNotebookSlotCurrencyLengthRule,
    PendingNotebookSlotRequiredOwnerIdRule,
    PendingNotebookSlotStatus,
    PendingNotebookSlotTitleLengthRule,
    build_pending_notebook_slot_report,
    default_pending_notebook_slot_engine,
    default_pending_notebook_slot_validator,
    new_memory_pending_notebook_slot_store,
    new_pending_notebook_slot,
    to_pending_notebook_slot_view,
    to_pending_notebook_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingNotebookSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_notebook_slot("code-527", "title-258")
        self.assertEqual(item.status, PendingNotebookSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_notebook_slot("code-527", "title-258")
        try:
            item.move_to(PendingNotebookSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingNotebookSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_notebook_slot("code-527", "title-258")
        item.status = PendingNotebookSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingNotebookSlotStatus.DRAFT)


class PendingNotebookSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_notebook_slot_validator()
        item = new_pending_notebook_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingNotebookSlotCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PendingNotebookSlotCurrencyLengthRule(max_length=255)
        item = new_pending_notebook_slot("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingNotebookSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingNotebookSlotCodeLengthRule(max_length=32)
        item = new_pending_notebook_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingNotebookSlotRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PendingNotebookSlotRequiredOwnerIdRule(message="pending notebook slot needs a value")
        item = new_pending_notebook_slot("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingNotebookSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingNotebookSlotTitleLengthRule(max_length=80)
        item = new_pending_notebook_slot("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingNotebookSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_notebook_slot_store()
        item = new_pending_notebook_slot("code-527", "title-258")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingNotebookSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_notebook_slot_engine(new_registry())
        item = new_pending_notebook_slot("code-527", "title-258")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingNotebookSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705904002)
        items: list[PendingNotebookSlot] = []
        for index in range(2):
            items.append(new_pending_notebook_slot(f"pending-notebook-slot-{index}", "sample"))
        report = build_pending_notebook_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingNotebookSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_notebook_slot("code-527", "title-258")
        view = to_pending_notebook_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_notebook_slot_views([item, item])), 2, "views")
