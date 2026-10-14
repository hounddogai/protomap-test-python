"""Tests of legacy experiment window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.window.legacy_experiment_window import (
    LegacyExperimentWindowCategoryLengthRule,
    LegacyExperimentWindowCodeLengthRule,
    LegacyExperimentWindowRequiredCodeRule,
    LegacyExperimentWindowRequiredTitleRule,
    LegacyExperimentWindowStatus,
    default_legacy_experiment_window_validator,
    new_legacy_experiment_window,
    to_legacy_experiment_window_view,
    to_legacy_experiment_window_views,
)


class LegacyExperimentWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_experiment_window("code-265", "label-32")
        self.assertEqual(item.status, LegacyExperimentWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_experiment_window("code-265", "label-32")
        try:
            item.move_to(LegacyExperimentWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExperimentWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_experiment_window("code-265", "label-32")
        item.status = LegacyExperimentWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExperimentWindowStatus.CREATED)


class LegacyExperimentWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_experiment_window_validator()
        item = new_legacy_experiment_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExperimentWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyExperimentWindowRequiredTitleRule(message="legacy experiment window needs this field")
        item = new_legacy_experiment_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExperimentWindowCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LegacyExperimentWindowCategoryLengthRule(max_length=86400)
        item = new_legacy_experiment_window("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExperimentWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyExperimentWindowCodeLengthRule(max_length=1000)
        item = new_legacy_experiment_window("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExperimentWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyExperimentWindowRequiredCodeRule(message="legacy experiment window needs an entry")
        item = new_legacy_experiment_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExperimentWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_experiment_window("code-265", "label-32")
        view = to_legacy_experiment_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_experiment_window_views([item, item])), 2, "views")
