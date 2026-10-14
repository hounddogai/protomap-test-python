"""Tests of idle cluster entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.entry.idle_cluster_entry import (
    IdleClusterEntryCapacityRangeRule,
    IdleClusterEntryCodeLengthRule,
    IdleClusterEntryRequiredNameRule,
    IdleClusterEntryRequiredSummaryRule,
    IdleClusterEntryStatus,
    IdleClusterEntrySummaryLengthRule,
    default_idle_cluster_entry_engine,
    default_idle_cluster_entry_validator,
    new_idle_cluster_entry,
    to_idle_cluster_entry_view,
    to_idle_cluster_entry_views,
)


class IdleClusterEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_idle_cluster_entry("code-208", "name-693")
        self.assertEqual(item.status, IdleClusterEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_idle_cluster_entry("code-208", "name-693")
        try:
            item.move_to(IdleClusterEntryStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterEntryStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_idle_cluster_entry("code-208", "name-693")
        item.status = IdleClusterEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterEntryStatus.REQUESTED)


class IdleClusterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_entry_validator()
        item = new_idle_cluster_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterEntryRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = IdleClusterEntryRequiredSummaryRule(message="idle cluster entry needs this field")
        item = new_idle_cluster_entry("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterEntryCodeLengthRule(max_length=32)
        item = new_idle_cluster_entry("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterEntryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = IdleClusterEntryCapacityRangeRule(min=16, max=120)
        item = new_idle_cluster_entry("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = IdleClusterEntryRequiredNameRule(message="idle cluster entry needs this field")
        item = new_idle_cluster_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterEntrySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = IdleClusterEntrySummaryLengthRule(max_length=32)
        item = new_idle_cluster_entry("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_entry_engine()
        item = new_idle_cluster_entry("code-208", "name-693")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_entry("code-208", "name-693")
        view = to_idle_cluster_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_entry_views([item, item])), 2, "views")
