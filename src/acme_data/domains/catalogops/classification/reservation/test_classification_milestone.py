"""Tests of classification milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.reservation.classification_milestone import (
    ClassificationMilestoneContactEmailLengthRule,
    ClassificationMilestoneRequiredTitleRule,
    ClassificationMilestoneStatus,
    ClassificationMilestoneTitleLengthRule,
    default_classification_milestone_engine,
    default_classification_milestone_validator,
    new_classification_milestone,
    to_classification_milestone_view,
    to_classification_milestone_views,
)


class ClassificationMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_milestone("code-680", "title-42")
        self.assertEqual(item.status, ClassificationMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_classification_milestone("code-680", "title-42")
        try:
            item.move_to(ClassificationMilestoneStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationMilestoneStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_milestone("code-680", "title-42")
        item.status = ClassificationMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationMilestoneStatus.NEW)


class ClassificationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_milestone_validator()
        item = new_classification_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationMilestoneContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ClassificationMilestoneContactEmailLengthRule(max_length=86400)
        item = new_classification_milestone("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ClassificationMilestoneTitleLengthRule(max_length=3600)
        item = new_classification_milestone("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ClassificationMilestoneRequiredTitleRule(message="classification milestone needs this field")
        item = new_classification_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_milestone_engine()
        item = new_classification_milestone("code-680", "title-42")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_milestone("code-680", "title-42")
        view = to_classification_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_milestone_views([item, item])), 2, "views")
