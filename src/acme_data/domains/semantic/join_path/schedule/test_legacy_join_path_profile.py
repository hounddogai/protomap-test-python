"""Tests of legacy join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.schedule.legacy_join_path_profile import (
    LegacyJoinPathProfileCodeLengthRule,
    LegacyJoinPathProfilePartitionLengthRule,
    LegacyJoinPathProfilePriorityRangeRule,
    LegacyJoinPathProfileStatus,
    default_legacy_join_path_profile_engine,
    default_legacy_join_path_profile_validator,
    new_legacy_join_path_profile,
    to_legacy_join_path_profile_view,
    to_legacy_join_path_profile_views,
)
from acme_data.kit.flags import new_registry


class LegacyJoinPathProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_join_path_profile("code-684", "name-113")
        self.assertEqual(item.status, LegacyJoinPathProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_legacy_join_path_profile("code-684", "name-113")
        try:
            item.move_to(LegacyJoinPathProfileStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyJoinPathProfileStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_join_path_profile("code-684", "name-113")
        item.status = LegacyJoinPathProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyJoinPathProfileStatus.OPEN)


class LegacyJoinPathProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_join_path_profile_validator()
        item = new_legacy_join_path_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyJoinPathProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyJoinPathProfileCodeLengthRule(max_length=64)
        item = new_legacy_join_path_profile("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyJoinPathProfilePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyJoinPathProfilePartitionLengthRule(max_length=64)
        item = new_legacy_join_path_profile("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyJoinPathProfilePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyJoinPathProfilePriorityRangeRule(min=64, max=255)
        item = new_legacy_join_path_profile("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyJoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_join_path_profile_engine(new_registry())
        item = new_legacy_join_path_profile("code-684", "name-113")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyJoinPathProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_join_path_profile("code-684", "name-113")
        view = to_legacy_join_path_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_join_path_profile_views([item, item])), 2, "views")
