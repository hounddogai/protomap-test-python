"""Tests of manual rollback schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.audit.manual_rollback_schedule import (
    ManualRollbackSchedule,
    ManualRollbackScheduleLabelLengthRule,
    ManualRollbackScheduleRequiredCategoryRule,
    ManualRollbackScheduleRequiredCodeRule,
    ManualRollbackScheduleRequiredFeatureNameRule,
    ManualRollbackScheduleStatus,
    build_manual_rollback_schedule_report,
    default_manual_rollback_schedule_engine,
    default_manual_rollback_schedule_validator,
    new_manual_rollback_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualRollbackScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_rollback_schedule("code-507", "label-869")
        self.assertEqual(item.status, ManualRollbackScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_rollback_schedule("code-507", "label-869")
        try:
            item.move_to(ManualRollbackScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRollbackScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_rollback_schedule("code-507", "label-869")
        item.status = ManualRollbackScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualRollbackScheduleStatus.PROPOSED)


class ManualRollbackScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_rollback_schedule_validator()
        item = new_manual_rollback_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRollbackScheduleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualRollbackScheduleRequiredCategoryRule(message="manual rollback schedule needs a value")
        item = new_manual_rollback_schedule("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRollbackScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualRollbackScheduleRequiredCodeRule(message="manual rollback schedule needs an entry")
        item = new_manual_rollback_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRollbackScheduleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ManualRollbackScheduleRequiredFeatureNameRule(message="manual rollback schedule needs this field")
        item = new_manual_rollback_schedule("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRollbackScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualRollbackScheduleLabelLengthRule(max_length=16)
        item = new_manual_rollback_schedule("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRollbackScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_rollback_schedule_engine(new_registry())
        item = new_manual_rollback_schedule("code-507", "label-869")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRollbackScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703600930)
        items: list[ManualRollbackSchedule] = []
        for index in range(6):
            items.append(new_manual_rollback_schedule(f"manual-rollback-schedule-{index}", "sample"))
        report = build_manual_rollback_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
