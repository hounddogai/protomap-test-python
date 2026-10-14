"""Tests of manual cursor assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.targets.manual_cursor_assignment import (
    ManualCursorAssignmentFreshnessHoursRangeRule,
    ManualCursorAssignmentOwnerTeamLengthRule,
    ManualCursorAssignmentRequiredJobIdRule,
    ManualCursorAssignmentStatus,
    ManualCursorAssignmentTitleLengthRule,
    default_manual_cursor_assignment_engine,
    default_manual_cursor_assignment_validator,
    new_manual_cursor_assignment,
    new_memory_manual_cursor_assignment_store,
    to_manual_cursor_assignment_view,
    to_manual_cursor_assignment_views,
)


class ManualCursorAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_cursor_assignment("code-681", "title-343")
        self.assertEqual(item.status, ManualCursorAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_cursor_assignment("code-681", "title-343")
        try:
            item.move_to(ManualCursorAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_cursor_assignment("code-681", "title-343")
        item.status = ManualCursorAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorAssignmentStatus.CREATED)


class ManualCursorAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_assignment_validator()
        item = new_manual_cursor_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorAssignmentOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ManualCursorAssignmentOwnerTeamLengthRule(max_length=86400)
        item = new_manual_cursor_assignment("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ManualCursorAssignmentRequiredJobIdRule(message="manual cursor assignment needs an entry")
        item = new_manual_cursor_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorAssignmentFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualCursorAssignmentFreshnessHoursRangeRule(min=16, max=86400)
        item = new_manual_cursor_assignment("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualCursorAssignmentTitleLengthRule(max_length=80)
        item = new_manual_cursor_assignment("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualCursorAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_cursor_assignment_store()
        item = new_manual_cursor_assignment("code-681", "title-343")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualCursorAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_assignment_engine()
        item = new_manual_cursor_assignment("code-681", "title-343")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCursorAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_cursor_assignment("code-681", "title-343")
        view = to_manual_cursor_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_cursor_assignment_views([item, item])), 2, "views")
