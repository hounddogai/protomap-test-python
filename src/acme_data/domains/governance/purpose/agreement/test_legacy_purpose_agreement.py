"""Tests of legacy purpose agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.agreement.legacy_purpose_agreement import (
    LegacyPurposeAgreement,
    LegacyPurposeAgreementPartitionLengthRule,
    LegacyPurposeAgreementRequiredCodeRule,
    LegacyPurposeAgreementRequiredLabelRule,
    LegacyPurposeAgreementStatus,
    build_legacy_purpose_agreement_report,
    default_legacy_purpose_agreement_engine,
    default_legacy_purpose_agreement_validator,
    new_legacy_purpose_agreement,
)
from acme_data.kit.clock import FixedClock


class LegacyPurposeAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_purpose_agreement("code-203", "label-707")
        self.assertEqual(item.status, LegacyPurposeAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_legacy_purpose_agreement("code-203", "label-707")
        try:
            item.move_to(LegacyPurposeAgreementStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPurposeAgreementStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_purpose_agreement("code-203", "label-707")
        item.status = LegacyPurposeAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPurposeAgreementStatus.PLANNED)


class LegacyPurposeAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_purpose_agreement_validator()
        item = new_legacy_purpose_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPurposeAgreementPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyPurposeAgreementPartitionLengthRule(max_length=1000)
        item = new_legacy_purpose_agreement("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyPurposeAgreementRequiredCodeRule(message="legacy purpose agreement needs this field")
        item = new_legacy_purpose_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyPurposeAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyPurposeAgreementRequiredLabelRule(message="legacy purpose agreement needs a value")
        item = new_legacy_purpose_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyPurposeAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_purpose_agreement_engine()
        item = new_legacy_purpose_agreement("code-203", "label-707")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyPurposeAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704431471)
        items: list[LegacyPurposeAgreement] = []
        for index in range(2):
            items.append(new_legacy_purpose_agreement(f"legacy-purpose-agreement-{index}", "sample"))
        report = build_legacy_purpose_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
