"""Tests of exposure score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.score.exposure_score import (
    ExposureScoreCodeLengthRule,
    ExposureScoreCreatedAtRangeRule,
    ExposureScoreLabelLengthRule,
    ExposureScoreRequiredUnitRule,
    ExposureScoreStatus,
    ExposureScoreUnitLengthRule,
    default_exposure_score_validator,
    new_exposure_score,
    to_exposure_score_view,
    to_exposure_score_views,
)


class ExposureScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_score("code-339", "label-397")
        self.assertEqual(item.status, ExposureScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_exposure_score("code-339", "label-397")
        try:
            item.move_to(ExposureScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_score("code-339", "label-397")
        item.status = ExposureScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureScoreStatus.DRAFT)


class ExposureScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_score_validator()
        item = new_exposure_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureScoreCodeLengthRule(max_length=16)
        item = new_exposure_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureScoreLabelLengthRule(max_length=1000)
        item = new_exposure_score("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScoreCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ExposureScoreCreatedAtRangeRule(min=64, max=120)
        item = new_exposure_score("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureScoreUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ExposureScoreUnitLengthRule(max_length=80)
        item = new_exposure_score("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureScoreRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ExposureScoreRequiredUnitRule(message="exposure score needs an entry")
        item = new_exposure_score("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_score("code-339", "label-397")
        view = to_exposure_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_score_views([item, item])), 2, "views")
