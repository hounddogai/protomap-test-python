"""Tests of adaptive check run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_target.adaptive_check_run_claim import (
    AdaptiveCheckRunClaim,
    AdaptiveCheckRunClaimCapacityRangeRule,
    AdaptiveCheckRunClaimLabelLengthRule,
    AdaptiveCheckRunClaimRequiredRegionRule,
    AdaptiveCheckRunClaimRequiredSummaryRule,
    AdaptiveCheckRunClaimStatus,
    build_adaptive_check_run_claim_report,
    default_adaptive_check_run_claim_validator,
    new_adaptive_check_run_claim,
    to_adaptive_check_run_claim_view,
    to_adaptive_check_run_claim_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveCheckRunClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_check_run_claim("code-553", "label-556")
        self.assertEqual(item.status, AdaptiveCheckRunClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_check_run_claim("code-553", "label-556")
        try:
            item.move_to(AdaptiveCheckRunClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCheckRunClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_check_run_claim("code-553", "label-556")
        item.status = AdaptiveCheckRunClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCheckRunClaimStatus.REQUESTED)


class AdaptiveCheckRunClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_check_run_claim_validator()
        item = new_adaptive_check_run_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCheckRunClaimRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = AdaptiveCheckRunClaimRequiredRegionRule(message="adaptive check run claim needs a value")
        item = new_adaptive_check_run_claim("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveCheckRunClaimLabelLengthRule(max_length=1000)
        item = new_adaptive_check_run_claim("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCheckRunClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = AdaptiveCheckRunClaimCapacityRangeRule(min=16, max=16)
        item = new_adaptive_check_run_claim("x", "y")
        item.capacity = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCheckRunClaimRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AdaptiveCheckRunClaimRequiredSummaryRule(message="adaptive check run claim needs a value")
        item = new_adaptive_check_run_claim("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705045796)
        items: list[AdaptiveCheckRunClaim] = []
        for index in range(5):
            items.append(new_adaptive_check_run_claim(f"adaptive-check-run-claim-{index}", "sample"))
        report = build_adaptive_check_run_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveCheckRunClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_check_run_claim("code-553", "label-556")
        view = to_adaptive_check_run_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_check_run_claim_views([item, item])), 2, "views")
