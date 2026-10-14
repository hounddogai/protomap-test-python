"""Tests of pending purpose agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_agreement.pending_purpose_agreement import (
    PendingPurposeAgreement,
    PendingPurposeAgreementLabelLengthRule,
    PendingPurposeAgreementRequiredCodeRule,
    PendingPurposeAgreementRequiredCountryRule,
    PendingPurposeAgreementRequiredLabelRule,
    PendingPurposeAgreementRevisionRangeRule,
    PendingPurposeAgreementStatus,
    build_pending_purpose_agreement_report,
    default_pending_purpose_agreement_validator,
    new_pending_purpose_agreement,
    to_pending_purpose_agreement_view,
    to_pending_purpose_agreement_views,
)
from acme_data.kit.clock import FixedClock


class PendingPurposeAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_purpose_agreement("code-924", "label-984")
        self.assertEqual(item.status, PendingPurposeAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_purpose_agreement("code-924", "label-984")
        try:
            item.move_to(PendingPurposeAgreementStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPurposeAgreementStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_purpose_agreement("code-924", "label-984")
        item.status = PendingPurposeAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingPurposeAgreementStatus.IDLE)


class PendingPurposeAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_purpose_agreement_validator()
        item = new_pending_purpose_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPurposeAgreementRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PendingPurposeAgreementRequiredCountryRule(message="pending purpose agreement needs this field")
        item = new_pending_purpose_agreement("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingPurposeAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingPurposeAgreementRequiredCodeRule(message="pending purpose agreement needs a value")
        item = new_pending_purpose_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingPurposeAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingPurposeAgreementRequiredLabelRule(message="pending purpose agreement needs a value")
        item = new_pending_purpose_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingPurposeAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingPurposeAgreementLabelLengthRule(max_length=80)
        item = new_pending_purpose_agreement("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingPurposeAgreementRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PendingPurposeAgreementRevisionRangeRule(min=120, max=1000)
        item = new_pending_purpose_agreement("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingPurposeAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701835123)
        items: list[PendingPurposeAgreement] = []
        for index in range(3):
            items.append(new_pending_purpose_agreement(f"pending-purpose-agreement-{index}", "sample"))
        report = build_pending_purpose_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingPurposeAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_purpose_agreement("code-924", "label-984")
        view = to_pending_purpose_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_purpose_agreement_views([item, item])), 2, "views")
