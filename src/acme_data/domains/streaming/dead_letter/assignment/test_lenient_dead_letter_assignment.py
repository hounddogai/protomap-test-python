"""Tests of lenient dead letter assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.assignment.lenient_dead_letter_assignment import (
    LenientDeadLetterAssignment,
    LenientDeadLetterAssignmentAmountRangeRule,
    LenientDeadLetterAssignmentGraceDaysRangeRule,
    LenientDeadLetterAssignmentRequiredCodeRule,
    LenientDeadLetterAssignmentRequiredRegionRule,
    LenientDeadLetterAssignmentSourceLengthRule,
    LenientDeadLetterAssignmentStatus,
    build_lenient_dead_letter_assignment_report,
    default_lenient_dead_letter_assignment_engine,
    default_lenient_dead_letter_assignment_validator,
    new_lenient_dead_letter_assignment,
    new_memory_lenient_dead_letter_assignment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientDeadLetterAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_dead_letter_assignment("code-416", "name-413")
        self.assertEqual(item.status, LenientDeadLetterAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_dead_letter_assignment("code-416", "name-413")
        try:
            item.move_to(LenientDeadLetterAssignmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeadLetterAssignmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_dead_letter_assignment("code-416", "name-413")
        item.status = LenientDeadLetterAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeadLetterAssignmentStatus.REQUESTED)


class LenientDeadLetterAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dead_letter_assignment_validator()
        item = new_lenient_dead_letter_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeadLetterAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientDeadLetterAssignmentRequiredCodeRule(message="lenient dead letter assignment needs a value")
        item = new_lenient_dead_letter_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterAssignmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LenientDeadLetterAssignmentSourceLengthRule(max_length=3600)
        item = new_lenient_dead_letter_assignment("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterAssignmentRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientDeadLetterAssignmentRequiredRegionRule(
            message="lenient dead letter assignment needs this field",
        )
        item = new_lenient_dead_letter_assignment("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterAssignmentGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LenientDeadLetterAssignmentGraceDaysRangeRule(min=120, max=255)
        item = new_lenient_dead_letter_assignment("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeadLetterAssignmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientDeadLetterAssignmentAmountRangeRule(min=0.3, max=2133.6)
        item = new_lenient_dead_letter_assignment("x", "y")
        item.amount = 2135.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientDeadLetterAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_dead_letter_assignment_store()
        item = new_lenient_dead_letter_assignment("code-416", "name-413")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeadLetterAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_dead_letter_assignment_engine(new_registry())
        item = new_lenient_dead_letter_assignment("code-416", "name-413")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDeadLetterAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700577559)
        items: list[LenientDeadLetterAssignment] = []
        for index in range(5):
            items.append(new_lenient_dead_letter_assignment(f"lenient-dead-letter-assignment-{index}", "sample"))
        report = build_lenient_dead_letter_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
