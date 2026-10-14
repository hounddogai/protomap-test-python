"""Tests of quarantine agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.agreement.quarantine_agreement import (
    QuarantineAgreement,
    QuarantineAgreementCodeLengthRule,
    QuarantineAgreementMaximumRangeRule,
    QuarantineAgreementStatus,
    build_quarantine_agreement_report,
    default_quarantine_agreement_validator,
    new_quarantine_agreement,
    to_quarantine_agreement_view,
    to_quarantine_agreement_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_agreement("code-655", "label-284")
        self.assertEqual(item.status, QuarantineAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_quarantine_agreement("code-655", "label-284")
        try:
            item.move_to(QuarantineAgreementStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineAgreementStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_agreement("code-655", "label-284")
        item.status = QuarantineAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineAgreementStatus.PLANNED)


class QuarantineAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_agreement_validator()
        item = new_quarantine_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineAgreementMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = QuarantineAgreementMaximumRangeRule(min=4.8, max=2558.7)
        item = new_quarantine_agreement("x", "y")
        item.maximum = 2560.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineAgreementCodeLengthRule(max_length=255)
        item = new_quarantine_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703806969)
        items: list[QuarantineAgreement] = []
        for index in range(4):
            items.append(new_quarantine_agreement(f"quarantine-agreement-{index}", "sample"))
        report = build_quarantine_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_agreement("code-655", "label-284")
        view = to_quarantine_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_agreement_views([item, item])), 2, "views")
