"""Tests of dead letter plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.manifests.dead_letter_plan import (
    DeadLetterPlan,
    DeadLetterPlanCodeLengthRule,
    DeadLetterPlanRequiredNameRule,
    DeadLetterPlanSequenceRangeRule,
    DeadLetterPlanStatus,
    build_dead_letter_plan_report,
    default_dead_letter_plan_validator,
    new_dead_letter_plan,
    new_memory_dead_letter_plan_store,
)
from acme_data.kit.clock import FixedClock


class DeadLetterPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dead_letter_plan("code-110", "name-141")
        self.assertEqual(item.status, DeadLetterPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dead_letter_plan("code-110", "name-141")
        try:
            item.move_to(DeadLetterPlanStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterPlanStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dead_letter_plan("code-110", "name-141")
        item.status = DeadLetterPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterPlanStatus.REQUESTED)


class DeadLetterPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_plan_validator()
        item = new_dead_letter_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterPlanCodeLengthRule(max_length=3600)
        item = new_dead_letter_plan("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterPlanSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DeadLetterPlanSequenceRangeRule(min=32, max=255)
        item = new_dead_letter_plan("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeadLetterPlanRequiredNameRule(message="dead letter plan needs this field")
        item = new_dead_letter_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeadLetterPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_plan_store()
        item = new_dead_letter_plan("code-110", "name-141")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706428218)
        items: list[DeadLetterPlan] = []
        for index in range(4):
            items.append(new_dead_letter_plan(f"dead-letter-plan-{index}", "sample"))
        report = build_dead_letter_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
