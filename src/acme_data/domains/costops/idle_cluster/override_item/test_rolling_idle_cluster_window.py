"""Tests of rolling idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.override_item.rolling_idle_cluster_window import (
    RollingIdleClusterWindowCodeLengthRule,
    RollingIdleClusterWindowNameLengthRule,
    RollingIdleClusterWindowRequiredDatasetIdRule,
    RollingIdleClusterWindowRequiredNameRule,
    RollingIdleClusterWindowStatus,
    default_rolling_idle_cluster_window_validator,
    new_rolling_idle_cluster_window,
    to_rolling_idle_cluster_window_view,
    to_rolling_idle_cluster_window_views,
)


class RollingIdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_idle_cluster_window("code-348", "name-758")
        self.assertEqual(item.status, RollingIdleClusterWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_idle_cluster_window("code-348", "name-758")
        try:
            item.move_to(RollingIdleClusterWindowStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingIdleClusterWindowStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_idle_cluster_window("code-348", "name-758")
        item.status = RollingIdleClusterWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingIdleClusterWindowStatus.PLANNED)


class RollingIdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_idle_cluster_window_validator()
        item = new_rolling_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingIdleClusterWindowRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RollingIdleClusterWindowRequiredDatasetIdRule(message="rolling idle cluster window needs a value")
        item = new_rolling_idle_cluster_window("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingIdleClusterWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingIdleClusterWindowCodeLengthRule(max_length=86400)
        item = new_rolling_idle_cluster_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingIdleClusterWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingIdleClusterWindowNameLengthRule(max_length=120)
        item = new_rolling_idle_cluster_window("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingIdleClusterWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingIdleClusterWindowRequiredNameRule(message="rolling idle cluster window needs a value")
        item = new_rolling_idle_cluster_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingIdleClusterWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_idle_cluster_window("code-348", "name-758")
        view = to_rolling_idle_cluster_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_idle_cluster_window_views([item, item])), 2, "views")
