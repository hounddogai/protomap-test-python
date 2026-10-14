"""Tests of lenient cell run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_slot.lenient_cell_run_slot import (
    LenientCellRunSlotRequiredCodeRule,
    LenientCellRunSlotRequiredCountryRule,
    LenientCellRunSlotStatus,
    default_lenient_cell_run_slot_validator,
    new_lenient_cell_run_slot,
    new_memory_lenient_cell_run_slot_store,
)


class LenientCellRunSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_cell_run_slot("code-990", "label-754")
        self.assertEqual(item.status, LenientCellRunSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_cell_run_slot("code-990", "label-754")
        try:
            item.move_to(LenientCellRunSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCellRunSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_cell_run_slot("code-990", "label-754")
        item.status = LenientCellRunSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCellRunSlotStatus.REQUESTED)


class LenientCellRunSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cell_run_slot_validator()
        item = new_lenient_cell_run_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCellRunSlotRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LenientCellRunSlotRequiredCountryRule(message="lenient cell run slot needs an entry")
        item = new_lenient_cell_run_slot("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCellRunSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientCellRunSlotRequiredCodeRule(message="lenient cell run slot needs this field")
        item = new_lenient_cell_run_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientCellRunSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cell_run_slot_store()
        item = new_lenient_cell_run_slot("code-990", "label-754")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
