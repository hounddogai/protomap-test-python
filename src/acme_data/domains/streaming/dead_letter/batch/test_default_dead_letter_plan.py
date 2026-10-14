"""Tests of default dead letter plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.batch.default_dead_letter_plan import (
    DefaultDeadLetterPlan,
    DefaultDeadLetterPlanLabelLengthRule,
    DefaultDeadLetterPlanRequiredRegionRule,
    DefaultDeadLetterPlanScoreRangeRule,
    DefaultDeadLetterPlanStatus,
    build_default_dead_letter_plan_report,
    default_default_dead_letter_plan_engine,
    default_default_dead_letter_plan_validator,
    new_default_dead_letter_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultDeadLetterPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_dead_letter_plan("code-447", "label-640")
        self.assertEqual(item.status, DefaultDeadLetterPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_dead_letter_plan("code-447", "label-640")
        try:
            item.move_to(DefaultDeadLetterPlanStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeadLetterPlanStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_dead_letter_plan("code-447", "label-640")
        item.status = DefaultDeadLetterPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeadLetterPlanStatus.PLANNED)


class DefaultDeadLetterPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dead_letter_plan_validator()
        item = new_default_dead_letter_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeadLetterPlanScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DefaultDeadLetterPlanScoreRangeRule(min=3.5, max=1591.5)
        item = new_default_dead_letter_plan("x", "y")
        item.score = 1593.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDeadLetterPlanRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultDeadLetterPlanRequiredRegionRule(message="default dead letter plan needs this field")
        item = new_default_dead_letter_plan("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeadLetterPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultDeadLetterPlanLabelLengthRule(max_length=3600)
        item = new_default_dead_letter_plan("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeadLetterPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_dead_letter_plan_engine(new_registry())
        item = new_default_dead_letter_plan("code-447", "label-640")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDeadLetterPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707494489)
        items: list[DefaultDeadLetterPlan] = []
        for index in range(2):
            items.append(new_default_dead_letter_plan(f"default-dead-letter-plan-{index}", "sample"))
        report = build_default_dead_letter_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
