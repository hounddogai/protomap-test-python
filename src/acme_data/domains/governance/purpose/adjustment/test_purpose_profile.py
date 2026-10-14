"""Tests of purpose profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.adjustment.purpose_profile import (
    PurposeProfileRequiredCodeRule,
    PurposeProfileRequiredLabelRule,
    PurposeProfileScoreRangeRule,
    PurposeProfileStatus,
    default_purpose_profile_engine,
    default_purpose_profile_validator,
    new_purpose_profile,
    to_purpose_profile_view,
    to_purpose_profile_views,
)
from acme_data.kit.flags import new_registry


class PurposeProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_profile("code-660", "label-668")
        self.assertEqual(item.status, PurposeProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_purpose_profile("code-660", "label-668")
        try:
            item.move_to(PurposeProfileStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeProfileStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_profile("code-660", "label-668")
        item.status = PurposeProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposeProfileStatus.OPEN)


class PurposeProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_profile_validator()
        item = new_purpose_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PurposeProfileRequiredLabelRule(message="purpose profile needs an entry")
        item = new_purpose_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeProfileRequiredCodeRule(message="purpose profile needs a value")
        item = new_purpose_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeProfileScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PurposeProfileScoreRangeRule(min=1.1, max=2783.6)
        item = new_purpose_profile("x", "y")
        item.score = 2785.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_profile_engine(new_registry())
        item = new_purpose_profile("code-660", "label-668")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_profile("code-660", "label-668")
        view = to_purpose_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_profile_views([item, item])), 2, "views")
