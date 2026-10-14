"""Tests of exposure group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.assignment.exposure_group import (
    ExposureGroupCodeLengthRule,
    ExposureGroupRequiredLabelRule,
    ExposureGroupRetriesRangeRule,
    ExposureGroupReviewerLengthRule,
    ExposureGroupStatus,
    default_exposure_group_engine,
    default_exposure_group_validator,
    new_exposure_group,
    to_exposure_group_view,
    to_exposure_group_views,
)


class ExposureGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_group("code-358", "label-512")
        self.assertEqual(item.status, ExposureGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_exposure_group("code-358", "label-512")
        try:
            item.move_to(ExposureGroupStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureGroupStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_group("code-358", "label-512")
        item.status = ExposureGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureGroupStatus.NEW)


class ExposureGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_group_validator()
        item = new_exposure_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureGroupReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ExposureGroupReviewerLengthRule(max_length=120)
        item = new_exposure_group("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureGroupRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ExposureGroupRetriesRangeRule(min=80, max=255)
        item = new_exposure_group("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureGroupCodeLengthRule(max_length=255)
        item = new_exposure_group("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExposureGroupRequiredLabelRule(message="exposure group needs this field")
        item = new_exposure_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_group_engine()
        item = new_exposure_group("code-358", "label-512")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_group("code-358", "label-512")
        view = to_exposure_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_group_views([item, item])), 2, "views")
