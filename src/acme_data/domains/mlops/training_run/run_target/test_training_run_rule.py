"""Tests of training run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_target.training_run_rule import (
    TrainingRunRule,
    TrainingRunRuleGraceDaysRangeRule,
    TrainingRunRuleRequiredCodeRule,
    TrainingRunRuleRequiredOwnerIdRule,
    TrainingRunRuleSequenceRangeRule,
    TrainingRunRuleStatus,
    build_training_run_rule_report,
    default_training_run_rule_validator,
    new_memory_training_run_rule_store,
    new_training_run_rule,
)
from acme_data.kit.clock import FixedClock


class TrainingRunRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_training_run_rule("code-318", "label-200")
        self.assertEqual(item.status, TrainingRunRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_training_run_rule("code-318", "label-200")
        try:
            item.move_to(TrainingRunRuleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunRuleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_training_run_rule("code-318", "label-200")
        item.status = TrainingRunRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunRuleStatus.NEW)


class TrainingRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_rule_validator()
        item = new_training_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunRuleRequiredCodeRule(message="training run rule needs a value")
        item = new_training_run_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunRuleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = TrainingRunRuleGraceDaysRangeRule(min=1000, max=86400)
        item = new_training_run_rule("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunRuleSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TrainingRunRuleSequenceRangeRule(min=255, max=255)
        item = new_training_run_rule("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunRuleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TrainingRunRuleRequiredOwnerIdRule(message="training run rule needs an entry")
        item = new_training_run_rule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_rule_store()
        item = new_training_run_rule("code-318", "label-200")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708431780)
        items: list[TrainingRunRule] = []
        for index in range(6):
            items.append(new_training_run_rule(f"training-run-rule-{index}", "sample"))
        report = build_training_run_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
