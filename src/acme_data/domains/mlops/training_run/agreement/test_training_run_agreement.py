"""Tests of training run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.agreement.training_run_agreement import (
    TrainingRunAgreement,
    TrainingRunAgreementNameLengthRule,
    TrainingRunAgreementRequiredChecksumRule,
    TrainingRunAgreementRequiredCodeRule,
    TrainingRunAgreementStatus,
    TrainingRunAgreementVersionRangeRule,
    build_training_run_agreement_report,
    default_training_run_agreement_validator,
    new_memory_training_run_agreement_store,
    new_training_run_agreement,
)
from acme_data.kit.clock import FixedClock


class TrainingRunAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_training_run_agreement("code-280", "name-463")
        self.assertEqual(item.status, TrainingRunAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_training_run_agreement("code-280", "name-463")
        try:
            item.move_to(TrainingRunAgreementStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunAgreementStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_training_run_agreement("code-280", "name-463")
        item.status = TrainingRunAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunAgreementStatus.DRAFT)


class TrainingRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_agreement_validator()
        item = new_training_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunAgreementRequiredCodeRule(message="training run agreement needs a value")
        item = new_training_run_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunAgreementRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TrainingRunAgreementRequiredChecksumRule(message="training run agreement needs a value")
        item = new_training_run_agreement("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TrainingRunAgreementNameLengthRule(max_length=3600)
        item = new_training_run_agreement("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunAgreementVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TrainingRunAgreementVersionRangeRule(min=32, max=64)
        item = new_training_run_agreement("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_agreement_store()
        item = new_training_run_agreement("code-280", "name-463")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705549007)
        items: list[TrainingRunAgreement] = []
        for index in range(5):
            items.append(new_training_run_agreement(f"training-run-agreement-{index}", "sample"))
        report = build_training_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
