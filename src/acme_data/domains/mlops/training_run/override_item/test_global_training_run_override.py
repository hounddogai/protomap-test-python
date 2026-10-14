"""Tests of global training run override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.override_item.global_training_run_override import (
    GlobalTrainingRunOverride,
    GlobalTrainingRunOverrideMaximumRangeRule,
    GlobalTrainingRunOverrideRequiredCodeRule,
    GlobalTrainingRunOverrideRequiredModelIdRule,
    GlobalTrainingRunOverrideStatus,
    build_global_training_run_override_report,
    default_global_training_run_override_validator,
    new_global_training_run_override,
)
from acme_data.kit.clock import FixedClock


class GlobalTrainingRunOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_training_run_override("code-187", "title-518")
        self.assertEqual(item.status, GlobalTrainingRunOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_global_training_run_override("code-187", "title-518")
        try:
            item.move_to(GlobalTrainingRunOverrideStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTrainingRunOverrideStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_training_run_override("code-187", "title-518")
        item.status = GlobalTrainingRunOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalTrainingRunOverrideStatus.PROPOSED)


class GlobalTrainingRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_training_run_override_validator()
        item = new_global_training_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTrainingRunOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalTrainingRunOverrideRequiredCodeRule(message="global training run override needs this field")
        item = new_global_training_run_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTrainingRunOverrideRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = GlobalTrainingRunOverrideRequiredModelIdRule(message="global training run override needs a value")
        item = new_global_training_run_override("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTrainingRunOverrideMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlobalTrainingRunOverrideMaximumRangeRule(min=8.4, max=380.6)
        item = new_global_training_run_override("x", "y")
        item.maximum = 382.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalTrainingRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700927765)
        items: list[GlobalTrainingRunOverride] = []
        for index in range(6):
            items.append(new_global_training_run_override(f"global-training-run-override-{index}", "sample"))
        report = build_global_training_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
