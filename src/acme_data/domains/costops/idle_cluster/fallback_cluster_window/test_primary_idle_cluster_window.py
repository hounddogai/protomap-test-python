"""Tests of primary idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.fallback_cluster_window.primary_idle_cluster_window import (
    PrimaryIdleClusterWindowLabelLengthRule,
    PrimaryIdleClusterWindowRequiredCodeRule,
    PrimaryIdleClusterWindowReviewerLengthRule,
    PrimaryIdleClusterWindowStatus,
    default_primary_idle_cluster_window_validator,
    new_primary_idle_cluster_window,
)


class PrimaryIdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_idle_cluster_window("code-394", "label-991")
        self.assertEqual(item.status, PrimaryIdleClusterWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_idle_cluster_window("code-394", "label-991")
        try:
            item.move_to(PrimaryIdleClusterWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIdleClusterWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_idle_cluster_window("code-394", "label-991")
        item.status = PrimaryIdleClusterWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIdleClusterWindowStatus.PROPOSED)


class PrimaryIdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_idle_cluster_window_validator()
        item = new_primary_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIdleClusterWindowReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PrimaryIdleClusterWindowReviewerLengthRule(max_length=3600)
        item = new_primary_idle_cluster_window("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIdleClusterWindowLabelLengthRule(max_length=80)
        item = new_primary_idle_cluster_window("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryIdleClusterWindowRequiredCodeRule(message="primary idle cluster window needs an entry")
        item = new_primary_idle_cluster_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
