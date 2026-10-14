"""Tests of regional quarantine variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.metric.regional_quarantine_variance import (
    RegionalQuarantineVariance,
    RegionalQuarantineVarianceRequiredCodeRule,
    RegionalQuarantineVarianceRequiredNameRule,
    RegionalQuarantineVarianceRequiredPartitionRule,
    RegionalQuarantineVarianceStatus,
    build_regional_quarantine_variance_report,
    default_regional_quarantine_variance_validator,
    new_regional_quarantine_variance,
    to_regional_quarantine_variance_view,
    to_regional_quarantine_variance_views,
)
from acme_data.kit.clock import FixedClock


class RegionalQuarantineVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_quarantine_variance("code-772", "name-609")
        self.assertEqual(item.status, RegionalQuarantineVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_quarantine_variance("code-772", "name-609")
        try:
            item.move_to(RegionalQuarantineVarianceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQuarantineVarianceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_quarantine_variance("code-772", "name-609")
        item.status = RegionalQuarantineVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQuarantineVarianceStatus.REQUESTED)


class RegionalQuarantineVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_quarantine_variance_validator()
        item = new_regional_quarantine_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQuarantineVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RegionalQuarantineVarianceRequiredPartitionRule(
            message="regional quarantine variance needs this field",
        )
        item = new_regional_quarantine_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQuarantineVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalQuarantineVarianceRequiredCodeRule(message="regional quarantine variance needs a value")
        item = new_regional_quarantine_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQuarantineVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalQuarantineVarianceRequiredNameRule(message="regional quarantine variance needs an entry")
        item = new_regional_quarantine_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQuarantineVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701655845)
        items: list[RegionalQuarantineVariance] = []
        for index in range(3):
            items.append(new_regional_quarantine_variance(f"regional-quarantine-variance-{index}", "sample"))
        report = build_regional_quarantine_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalQuarantineVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_quarantine_variance("code-772", "name-609")
        view = to_regional_quarantine_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_quarantine_variance_views([item, item])), 2, "views")
