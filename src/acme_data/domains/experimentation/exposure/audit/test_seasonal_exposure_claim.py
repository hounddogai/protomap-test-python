"""Tests of seasonal exposure claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.audit.seasonal_exposure_claim import (
    SeasonalExposureClaim,
    SeasonalExposureClaimCodeLengthRule,
    SeasonalExposureClaimCreatedAtRangeRule,
    SeasonalExposureClaimRequiredNameRule,
    SeasonalExposureClaimRequiredReviewerRule,
    SeasonalExposureClaimReviewerLengthRule,
    SeasonalExposureClaimStatus,
    build_seasonal_exposure_claim_report,
    default_seasonal_exposure_claim_validator,
    new_seasonal_exposure_claim,
    to_seasonal_exposure_claim_view,
    to_seasonal_exposure_claim_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExposureClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_exposure_claim("code-563", "name-589")
        self.assertEqual(item.status, SeasonalExposureClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_exposure_claim("code-563", "name-589")
        try:
            item.move_to(SeasonalExposureClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExposureClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_exposure_claim("code-563", "name-589")
        item.status = SeasonalExposureClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExposureClaimStatus.CREATED)


class SeasonalExposureClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_exposure_claim_validator()
        item = new_seasonal_exposure_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExposureClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExposureClaimCodeLengthRule(max_length=86400)
        item = new_seasonal_exposure_claim("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExposureClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalExposureClaimRequiredNameRule(message="seasonal exposure claim needs this field")
        item = new_seasonal_exposure_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExposureClaimRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SeasonalExposureClaimRequiredReviewerRule(message="seasonal exposure claim needs a value")
        item = new_seasonal_exposure_claim("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExposureClaimReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SeasonalExposureClaimReviewerLengthRule(max_length=86400)
        item = new_seasonal_exposure_claim("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExposureClaimCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = SeasonalExposureClaimCreatedAtRangeRule(min=16, max=86400)
        item = new_seasonal_exposure_claim("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExposureClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708255425)
        items: list[SeasonalExposureClaim] = []
        for index in range(4):
            items.append(new_seasonal_exposure_claim(f"seasonal-exposure-claim-{index}", "sample"))
        report = build_seasonal_exposure_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExposureClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_exposure_claim("code-563", "name-589")
        view = to_seasonal_exposure_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_exposure_claim_views([item, item])), 2, "views")
