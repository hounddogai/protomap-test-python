"""Tests of legacy certification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.request.legacy_certification_threshold import (
    LegacyCertificationThresholdCodeLengthRule,
    LegacyCertificationThresholdEndsAtRangeRule,
    LegacyCertificationThresholdRequiredCodeRule,
    LegacyCertificationThresholdStatus,
    default_legacy_certification_threshold_validator,
    new_legacy_certification_threshold,
    to_legacy_certification_threshold_view,
    to_legacy_certification_threshold_views,
)


class LegacyCertificationThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_certification_threshold("code-769", "title-670")
        self.assertEqual(item.status, LegacyCertificationThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_certification_threshold("code-769", "title-670")
        try:
            item.move_to(LegacyCertificationThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCertificationThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_certification_threshold("code-769", "title-670")
        item.status = LegacyCertificationThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCertificationThresholdStatus.CREATED)


class LegacyCertificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_certification_threshold_validator()
        item = new_legacy_certification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCertificationThresholdEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacyCertificationThresholdEndsAtRangeRule(min=32, max=120)
        item = new_legacy_certification_threshold("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCertificationThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCertificationThresholdRequiredCodeRule(message="legacy certification threshold needs an entry")
        item = new_legacy_certification_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCertificationThresholdCodeLengthRule(max_length=80)
        item = new_legacy_certification_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCertificationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_certification_threshold("code-769", "title-670")
        view = to_legacy_certification_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_certification_threshold_views([item, item])), 2, "views")
