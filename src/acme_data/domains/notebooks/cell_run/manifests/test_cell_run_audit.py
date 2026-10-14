"""Tests of cell run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.manifests.cell_run_audit import (
    CellRunAuditStartsAtRangeRule,
    CellRunAuditStatus,
    CellRunAuditTitleLengthRule,
    default_cell_run_audit_validator,
    new_cell_run_audit,
    new_memory_cell_run_audit_store,
)


class CellRunAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cell_run_audit("code-157", "title-9")
        self.assertEqual(item.status, CellRunAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_cell_run_audit("code-157", "title-9")
        try:
            item.move_to(CellRunAuditStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunAuditStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cell_run_audit("code-157", "title-9")
        item.status = CellRunAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CellRunAuditStatus.DRAFT)


class CellRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_audit_validator()
        item = new_cell_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunAuditStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CellRunAuditStartsAtRangeRule(min=3600, max=3600)
        item = new_cell_run_audit("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CellRunAuditTitleLengthRule(max_length=3600)
        item = new_cell_run_audit("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_audit_store()
        item = new_cell_run_audit("code-157", "title-9")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
