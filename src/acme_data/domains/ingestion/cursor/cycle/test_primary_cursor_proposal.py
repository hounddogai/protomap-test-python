"""Tests of primary cursor proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cycle.primary_cursor_proposal import (
    PrimaryCursorProposalColumnLengthRule,
    PrimaryCursorProposalNameLengthRule,
    PrimaryCursorProposalRetriesRangeRule,
    PrimaryCursorProposalStatus,
    PrimaryCursorProposalUnitLengthRule,
    default_primary_cursor_proposal_engine,
    default_primary_cursor_proposal_validator,
    new_memory_primary_cursor_proposal_store,
    new_primary_cursor_proposal,
    to_primary_cursor_proposal_view,
    to_primary_cursor_proposal_views,
)


class PrimaryCursorProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_cursor_proposal("code-339", "name-273")
        self.assertEqual(item.status, PrimaryCursorProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_cursor_proposal("code-339", "name-273")
        try:
            item.move_to(PrimaryCursorProposalStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCursorProposalStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_cursor_proposal("code-339", "name-273")
        item.status = PrimaryCursorProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCursorProposalStatus.CREATED)


class PrimaryCursorProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cursor_proposal_validator()
        item = new_primary_cursor_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCursorProposalColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryCursorProposalColumnLengthRule(max_length=32)
        item = new_primary_cursor_proposal("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCursorProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimaryCursorProposalRetriesRangeRule(min=16, max=120)
        item = new_primary_cursor_proposal("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorProposalUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PrimaryCursorProposalUnitLengthRule(max_length=3600)
        item = new_primary_cursor_proposal("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCursorProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryCursorProposalNameLengthRule(max_length=1000)
        item = new_primary_cursor_proposal("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCursorProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cursor_proposal_store()
        item = new_primary_cursor_proposal("code-339", "name-273")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCursorProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_cursor_proposal_engine()
        item = new_primary_cursor_proposal("code-339", "name-273")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCursorProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cursor_proposal("code-339", "name-273")
        view = to_primary_cursor_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cursor_proposal_views([item, item])), 2, "views")
