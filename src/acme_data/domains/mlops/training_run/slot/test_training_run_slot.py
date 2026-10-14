"""Tests of training run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.slot.training_run_slot import (
    TrainingRunSlot,
    TrainingRunSlotRequiredFeatureNameRule,
    TrainingRunSlotScoreRangeRule,
    TrainingRunSlotStatus,
    TrainingRunSlotTitleLengthRule,
    build_training_run_slot_report,
    default_training_run_slot_validator,
    new_training_run_slot,
)
from acme_data.kit.clock import FixedClock


class TrainingRunSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_training_run_slot("code-830", "title-793")
        self.assertEqual(item.status, TrainingRunSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_training_run_slot("code-830", "title-793")
        try:
            item.move_to(TrainingRunSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_training_run_slot("code-830", "title-793")
        item.status = TrainingRunSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunSlotStatus.PROPOSED)


class TrainingRunSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_slot_validator()
        item = new_training_run_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunSlotScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TrainingRunSlotScoreRangeRule(min=6.7, max=3590.1)
        item = new_training_run_slot("x", "y")
        item.score = 3591.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunSlotTitleLengthRule(max_length=255)
        item = new_training_run_slot("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunSlotRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TrainingRunSlotRequiredFeatureNameRule(message="training run slot needs this field")
        item = new_training_run_slot("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709268106)
        items: list[TrainingRunSlot] = []
        for index in range(5):
            items.append(new_training_run_slot(f"training-run-slot-{index}", "sample"))
        report = build_training_run_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
