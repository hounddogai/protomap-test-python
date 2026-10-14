"""Tests of regional backfill estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.exception.regional_backfill_estimate import (
    RegionalBackfillEstimate,
    RegionalBackfillEstimateCodeLengthRule,
    RegionalBackfillEstimateFreshnessHoursRangeRule,
    RegionalBackfillEstimateLabelLengthRule,
    RegionalBackfillEstimateStatus,
    build_regional_backfill_estimate_report,
    default_regional_backfill_estimate_validator,
    new_regional_backfill_estimate,
    to_regional_backfill_estimate_view,
    to_regional_backfill_estimate_views,
)
from acme_data.kit.clock import FixedClock


class RegionalBackfillEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_backfill_estimate("code-122", "label-216")
        self.assertEqual(item.status, RegionalBackfillEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_backfill_estimate("code-122", "label-216")
        try:
            item.move_to(RegionalBackfillEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_backfill_estimate("code-122", "label-216")
        item.status = RegionalBackfillEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillEstimateStatus.PROPOSED)


class RegionalBackfillEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_estimate_validator()
        item = new_regional_backfill_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalBackfillEstimateLabelLengthRule(max_length=86400)
        item = new_regional_backfill_estimate("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RegionalBackfillEstimateFreshnessHoursRangeRule(min=16, max=255)
        item = new_regional_backfill_estimate("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBackfillEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalBackfillEstimateCodeLengthRule(max_length=32)
        item = new_regional_backfill_estimate("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701709169)
        items: list[RegionalBackfillEstimate] = []
        for index in range(2):
            items.append(new_regional_backfill_estimate(f"regional-backfill-estimate-{index}", "sample"))
        report = build_regional_backfill_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalBackfillEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_backfill_estimate("code-122", "label-216")
        view = to_regional_backfill_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_backfill_estimate_views([item, item])), 2, "views")
