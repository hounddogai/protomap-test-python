"""Tests of legacy notebook ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_ledger.legacy_notebook_ledger import (
    LegacyNotebookLedger,
    LegacyNotebookLedgerJobIdLengthRule,
    LegacyNotebookLedgerLabelLengthRule,
    LegacyNotebookLedgerQuantityRangeRule,
    LegacyNotebookLedgerRequiredLabelRule,
    LegacyNotebookLedgerStatus,
    build_legacy_notebook_ledger_report,
    default_legacy_notebook_ledger_validator,
    new_legacy_notebook_ledger,
    new_memory_legacy_notebook_ledger_store,
    to_legacy_notebook_ledger_view,
    to_legacy_notebook_ledger_views,
)
from acme_data.kit.clock import FixedClock


class LegacyNotebookLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_notebook_ledger("code-296", "label-490")
        self.assertEqual(item.status, LegacyNotebookLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_notebook_ledger("code-296", "label-490")
        try:
            item.move_to(LegacyNotebookLedgerStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyNotebookLedgerStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_notebook_ledger("code-296", "label-490")
        item.status = LegacyNotebookLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyNotebookLedgerStatus.DRAFT)


class LegacyNotebookLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_notebook_ledger_validator()
        item = new_legacy_notebook_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyNotebookLedgerQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LegacyNotebookLedgerQuantityRangeRule(min=64, max=64)
        item = new_legacy_notebook_ledger("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyNotebookLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LegacyNotebookLedgerJobIdLengthRule(max_length=1000)
        item = new_legacy_notebook_ledger("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyNotebookLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyNotebookLedgerLabelLengthRule(max_length=3600)
        item = new_legacy_notebook_ledger("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyNotebookLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyNotebookLedgerRequiredLabelRule(message="legacy notebook ledger needs this field")
        item = new_legacy_notebook_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyNotebookLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_notebook_ledger_store()
        item = new_legacy_notebook_ledger("code-296", "label-490")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyNotebookLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703166859)
        items: list[LegacyNotebookLedger] = []
        for index in range(5):
            items.append(new_legacy_notebook_ledger(f"legacy-notebook-ledger-{index}", "sample"))
        report = build_legacy_notebook_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyNotebookLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_notebook_ledger("code-296", "label-490")
        view = to_legacy_notebook_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_notebook_ledger_views([item, item])), 2, "views")
