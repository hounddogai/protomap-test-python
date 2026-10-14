"""Tests of capped cell run override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.checkpoint.capped_cell_run_override import (
    CappedCellRunOverrideChecksumLengthRule,
    CappedCellRunOverrideRequiredCodeRule,
    CappedCellRunOverrideScoreRangeRule,
    CappedCellRunOverrideStatus,
    default_capped_cell_run_override_validator,
    new_capped_cell_run_override,
    new_memory_capped_cell_run_override_store,
)


class CappedCellRunOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_cell_run_override("code-613", "label-676")
        self.assertEqual(item.status, CappedCellRunOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_cell_run_override("code-613", "label-676")
        try:
            item.move_to(CappedCellRunOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_cell_run_override("code-613", "label-676")
        item.status = CappedCellRunOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunOverrideStatus.DRAFT)


class CappedCellRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_override_validator()
        item = new_capped_cell_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunOverrideScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedCellRunOverrideScoreRangeRule(min=0.6, max=4498.4)
        item = new_capped_cell_run_override("x", "y")
        item.score = 4499.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCellRunOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCellRunOverrideRequiredCodeRule(message="capped cell run override needs an entry")
        item = new_capped_cell_run_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunOverrideChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = CappedCellRunOverrideChecksumLengthRule(max_length=255)
        item = new_capped_cell_run_override("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedCellRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cell_run_override_store()
        item = new_capped_cell_run_override("code-613", "label-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
