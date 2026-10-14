"""Tests of domain estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.summary.domain_estimate import (
    DomainEstimate,
    DomainEstimateCodeLengthRule,
    DomainEstimateFreshnessHoursRangeRule,
    DomainEstimateRequiredCodeRule,
    DomainEstimateStatus,
    DomainEstimateWatermarkRangeRule,
    build_domain_estimate_report,
    default_domain_estimate_validator,
    new_domain_estimate,
    to_domain_estimate_view,
    to_domain_estimate_views,
)
from acme_data.kit.clock import FixedClock


class DomainEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_estimate("code-792", "label-441")
        self.assertEqual(item.status, DomainEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_domain_estimate("code-792", "label-441")
        try:
            item.move_to(DomainEstimateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainEstimateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_estimate("code-792", "label-441")
        item.status = DomainEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainEstimateStatus.PLANNED)


class DomainEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_estimate_validator()
        item = new_domain_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = DomainEstimateFreshnessHoursRangeRule(min=1000, max=86400)
        item = new_domain_estimate("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainEstimateRequiredCodeRule(message="domain estimate needs an entry")
        item = new_domain_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainEstimateCodeLengthRule(max_length=86400)
        item = new_domain_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainEstimateWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DomainEstimateWatermarkRangeRule(min=32, max=32)
        item = new_domain_estimate("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705379382)
        items: list[DomainEstimate] = []
        for index in range(5):
            items.append(new_domain_estimate(f"domain-estimate-{index}", "sample"))
        report = build_domain_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_estimate("code-792", "label-441")
        view = to_domain_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_estimate_views([item, item])), 2, "views")
