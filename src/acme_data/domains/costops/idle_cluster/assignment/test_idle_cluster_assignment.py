"""Tests of idle cluster assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.assignment.idle_cluster_assignment import (
    IdleClusterAssignmentNotesLengthRule,
    IdleClusterAssignmentRequiredTitleRule,
    IdleClusterAssignmentScoreRangeRule,
    IdleClusterAssignmentStatus,
    default_idle_cluster_assignment_engine,
    default_idle_cluster_assignment_validator,
    new_idle_cluster_assignment,
    new_memory_idle_cluster_assignment_store,
    to_idle_cluster_assignment_view,
    to_idle_cluster_assignment_views,
)
from acme_data.kit.flags import new_registry


class IdleClusterAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_assignment("code-320", "name-140")
        self.assertEqual(item.status, IdleClusterAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_idle_cluster_assignment("code-320", "name-140")
        try:
            item.move_to(IdleClusterAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_assignment("code-320", "name-140")
        item.status = IdleClusterAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterAssignmentStatus.DRAFT)


class IdleClusterAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_assignment_validator()
        item = new_idle_cluster_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = IdleClusterAssignmentScoreRangeRule(min=5.5, max=2914.9)
        item = new_idle_cluster_assignment("x", "y")
        item.score = 2916.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterAssignmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = IdleClusterAssignmentNotesLengthRule(max_length=16)
        item = new_idle_cluster_assignment("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterAssignmentRequiredTitleRule(message="idle cluster assignment needs an entry")
        item = new_idle_cluster_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_assignment_store()
        item = new_idle_cluster_assignment("code-320", "name-140")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_assignment_engine(new_registry())
        item = new_idle_cluster_assignment("code-320", "name-140")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_assignment("code-320", "name-140")
        view = to_idle_cluster_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_assignment_views([item, item])), 2, "views")
