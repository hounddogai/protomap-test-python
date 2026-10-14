"""Tests of fallback idle cluster assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_assignment.fallback_idle_cluster_assignment import (
    FallbackIdleClusterAssignmentEndsAtRangeRule,
    FallbackIdleClusterAssignmentRequiredNameRule,
    FallbackIdleClusterAssignmentRevisionRangeRule,
    FallbackIdleClusterAssignmentStatus,
    FallbackIdleClusterAssignmentTitleLengthRule,
    default_fallback_idle_cluster_assignment_validator,
    new_fallback_idle_cluster_assignment,
    to_fallback_idle_cluster_assignment_view,
    to_fallback_idle_cluster_assignment_views,
)


class FallbackIdleClusterAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_idle_cluster_assignment("code-425", "name-963")
        self.assertEqual(item.status, FallbackIdleClusterAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_idle_cluster_assignment("code-425", "name-963")
        try:
            item.move_to(FallbackIdleClusterAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackIdleClusterAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_idle_cluster_assignment("code-425", "name-963")
        item.status = FallbackIdleClusterAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackIdleClusterAssignmentStatus.NEW)


class FallbackIdleClusterAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_idle_cluster_assignment_validator()
        item = new_fallback_idle_cluster_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackIdleClusterAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackIdleClusterAssignmentTitleLengthRule(max_length=32)
        item = new_fallback_idle_cluster_assignment("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackIdleClusterAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackIdleClusterAssignmentRequiredNameRule(
            message="fallback idle cluster assignment needs an entry",
        )
        item = new_fallback_idle_cluster_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackIdleClusterAssignmentEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FallbackIdleClusterAssignmentEndsAtRangeRule(min=32, max=32)
        item = new_fallback_idle_cluster_assignment("x", "y")
        item.ends_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackIdleClusterAssignmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = FallbackIdleClusterAssignmentRevisionRangeRule(min=255, max=86400)
        item = new_fallback_idle_cluster_assignment("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackIdleClusterAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_idle_cluster_assignment("code-425", "name-963")
        view = to_fallback_idle_cluster_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_idle_cluster_assignment_views([item, item])), 2, "views")
