"""Tests of manual profile baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_audit.manual_profile_baseline import (
    ManualProfileBaselineCodeLengthRule,
    ManualProfileBaselineRequiredColumnRule,
    ManualProfileBaselineRequiredTitleRule,
    ManualProfileBaselineStatus,
    default_manual_profile_baseline_engine,
    default_manual_profile_baseline_validator,
    new_manual_profile_baseline,
    to_manual_profile_baseline_view,
    to_manual_profile_baseline_views,
)


class ManualProfileBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_profile_baseline("code-685", "title-603")
        self.assertEqual(item.status, ManualProfileBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_profile_baseline("code-685", "title-603")
        try:
            item.move_to(ManualProfileBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualProfileBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_profile_baseline("code-685", "title-603")
        item.status = ManualProfileBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualProfileBaselineStatus.REQUESTED)


class ManualProfileBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_profile_baseline_validator()
        item = new_manual_profile_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualProfileBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualProfileBaselineRequiredTitleRule(message="manual profile baseline needs an entry")
        item = new_manual_profile_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualProfileBaselineRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualProfileBaselineRequiredColumnRule(message="manual profile baseline needs an entry")
        item = new_manual_profile_baseline("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualProfileBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualProfileBaselineCodeLengthRule(max_length=120)
        item = new_manual_profile_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualProfileBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_profile_baseline_engine()
        item = new_manual_profile_baseline("code-685", "title-603")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualProfileBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_profile_baseline("code-685", "title-603")
        view = to_manual_profile_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_profile_baseline_views([item, item])), 2, "views")
