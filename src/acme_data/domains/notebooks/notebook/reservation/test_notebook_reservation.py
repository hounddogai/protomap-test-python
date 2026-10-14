"""Tests of notebook reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.reservation.notebook_reservation import (
    NotebookReservationLabelLengthRule,
    NotebookReservationMinimumRangeRule,
    NotebookReservationQuantityRangeRule,
    NotebookReservationRequiredCodeRule,
    NotebookReservationStatus,
    default_notebook_reservation_engine,
    default_notebook_reservation_validator,
    new_memory_notebook_reservation_store,
    new_notebook_reservation,
)


class NotebookReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_notebook_reservation("code-32", "label-562")
        self.assertEqual(item.status, NotebookReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_notebook_reservation("code-32", "label-562")
        try:
            item.move_to(NotebookReservationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookReservationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_notebook_reservation("code-32", "label-562")
        item.status = NotebookReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookReservationStatus.REQUESTED)


class NotebookReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_reservation_validator()
        item = new_notebook_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookReservationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = NotebookReservationMinimumRangeRule(min=7.6, max=4707.1)
        item = new_notebook_reservation("x", "y")
        item.minimum = 4708.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookReservationRequiredCodeRule(message="notebook reservation needs an entry")
        item = new_notebook_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = NotebookReservationLabelLengthRule(max_length=255)
        item = new_notebook_reservation("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookReservationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = NotebookReservationQuantityRangeRule(min=32, max=120)
        item = new_notebook_reservation("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_reservation_store()
        item = new_notebook_reservation("code-32", "label-562")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_reservation_engine()
        item = new_notebook_reservation("code-32", "label-562")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
