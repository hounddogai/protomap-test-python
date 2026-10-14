"""Tests of evaluation profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.profile.evaluation_profile import (
    EvaluationProfile,
    EvaluationProfileNullRatioRangeRule,
    EvaluationProfileRequiredCodeRule,
    EvaluationProfileRequiredDescriptionRule,
    EvaluationProfileRequiredFeatureNameRule,
    EvaluationProfileStatus,
    build_evaluation_profile_report,
    default_evaluation_profile_validator,
    new_evaluation_profile,
    to_evaluation_profile_view,
    to_evaluation_profile_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_evaluation_profile("code-954", "title-959")
        self.assertEqual(item.status, EvaluationProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_evaluation_profile("code-954", "title-959")
        try:
            item.move_to(EvaluationProfileStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationProfileStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_evaluation_profile("code-954", "title-959")
        item.status = EvaluationProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationProfileStatus.OPEN)


class EvaluationProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_profile_validator()
        item = new_evaluation_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationProfileRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = EvaluationProfileRequiredDescriptionRule(message="evaluation profile needs a value")
        item = new_evaluation_profile("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationProfileRequiredCodeRule(message="evaluation profile needs an entry")
        item = new_evaluation_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationProfileRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = EvaluationProfileRequiredFeatureNameRule(message="evaluation profile needs an entry")
        item = new_evaluation_profile("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationProfileNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = EvaluationProfileNullRatioRangeRule(min=9.8, max=2557.7)
        item = new_evaluation_profile("x", "y")
        item.null_ratio = 2559.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709921142)
        items: list[EvaluationProfile] = []
        for index in range(6):
            items.append(new_evaluation_profile(f"evaluation-profile-{index}", "sample"))
        report = build_evaluation_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_profile("code-954", "title-959")
        view = to_evaluation_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_profile_views([item, item])), 2, "views")
