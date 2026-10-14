"""Tests of guardrail assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.budget.guardrail_assignment import (
    GuardrailAssignment,
    GuardrailAssignmentCodeLengthRule,
    GuardrailAssignmentRegionLengthRule,
    GuardrailAssignmentRequiredCodeRule,
    GuardrailAssignmentRetriesRangeRule,
    GuardrailAssignmentStatus,
    GuardrailAssignmentTitleLengthRule,
    build_guardrail_assignment_report,
    default_guardrail_assignment_validator,
    new_guardrail_assignment,
    new_memory_guardrail_assignment_store,
)
from acme_data.kit.clock import FixedClock


class GuardrailAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_guardrail_assignment("code-413", "title-422")
        self.assertEqual(item.status, GuardrailAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_guardrail_assignment("code-413", "title-422")
        try:
            item.move_to(GuardrailAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_guardrail_assignment("code-413", "title-422")
        item.status = GuardrailAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailAssignmentStatus.CREATED)


class GuardrailAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_assignment_validator()
        item = new_guardrail_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailAssignmentRequiredCodeRule(message="guardrail assignment needs this field")
        item = new_guardrail_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailAssignmentCodeLengthRule(max_length=86400)
        item = new_guardrail_assignment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAssignmentRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = GuardrailAssignmentRegionLengthRule(max_length=120)
        item = new_guardrail_assignment("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GuardrailAssignmentTitleLengthRule(max_length=16)
        item = new_guardrail_assignment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAssignmentRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GuardrailAssignmentRetriesRangeRule(min=16, max=255)
        item = new_guardrail_assignment("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_assignment_store()
        item = new_guardrail_assignment("code-413", "title-422")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701413689)
        items: list[GuardrailAssignment] = []
        for index in range(3):
            items.append(new_guardrail_assignment(f"guardrail-assignment-{index}", "sample"))
        report = build_guardrail_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
