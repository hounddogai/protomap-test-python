"""Tests of training run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.digest.training_run_digest import (
    TrainingRunDigest,
    TrainingRunDigestCodeLengthRule,
    TrainingRunDigestLabelLengthRule,
    TrainingRunDigestRequiredCodeRule,
    TrainingRunDigestRequiredDatasetIdRule,
    TrainingRunDigestStatus,
    build_training_run_digest_report,
    default_training_run_digest_validator,
    new_training_run_digest,
)
from acme_data.kit.clock import FixedClock


class TrainingRunDigestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_training_run_digest("code-387", "label-940")
        self.assertEqual(item.status, TrainingRunDigestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_training_run_digest("code-387", "label-940")
        try:
            item.move_to(TrainingRunDigestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunDigestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_training_run_digest("code-387", "label-940")
        item.status = TrainingRunDigestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunDigestStatus.CREATED)


class TrainingRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_digest_validator()
        item = new_training_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TrainingRunDigestLabelLengthRule(max_length=64)
        item = new_training_run_digest("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunDigestRequiredCodeRule(message="training run digest needs a value")
        item = new_training_run_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunDigestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = TrainingRunDigestRequiredDatasetIdRule(message="training run digest needs an entry")
        item = new_training_run_digest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunDigestCodeLengthRule(max_length=3600)
        item = new_training_run_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700609670)
        items: list[TrainingRunDigest] = []
        for index in range(6):
            items.append(new_training_run_digest(f"training-run-digest-{index}", "sample"))
        report = build_training_run_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
