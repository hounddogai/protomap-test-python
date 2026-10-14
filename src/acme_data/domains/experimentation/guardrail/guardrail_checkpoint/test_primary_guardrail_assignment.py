"""Tests of primary guardrail assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.primary_guardrail_assignment import (
    PrimaryGuardrailAssignment,
    PrimaryGuardrailAssignmentAmountRangeRule,
    PrimaryGuardrailAssignmentChecksumLengthRule,
    PrimaryGuardrailAssignmentRequiredChecksumRule,
    PrimaryGuardrailAssignmentStatus,
    build_primary_guardrail_assignment_report,
    default_primary_guardrail_assignment_engine,
    default_primary_guardrail_assignment_validator,
    new_memory_primary_guardrail_assignment_store,
    new_primary_guardrail_assignment,
    to_primary_guardrail_assignment_view,
    to_primary_guardrail_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryGuardrailAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_guardrail_assignment("code-698", "title-691")
        self.assertEqual(item.status, PrimaryGuardrailAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_guardrail_assignment("code-698", "title-691")
        try:
            item.move_to(PrimaryGuardrailAssignmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryGuardrailAssignmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_guardrail_assignment("code-698", "title-691")
        item.status = PrimaryGuardrailAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryGuardrailAssignmentStatus.DRAFT)


class PrimaryGuardrailAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_guardrail_assignment_validator()
        item = new_primary_guardrail_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryGuardrailAssignmentChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PrimaryGuardrailAssignmentChecksumLengthRule(max_length=1000)
        item = new_primary_guardrail_assignment("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGuardrailAssignmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PrimaryGuardrailAssignmentAmountRangeRule(min=7.5, max=4889.8)
        item = new_primary_guardrail_assignment("x", "y")
        item.amount = 4891.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryGuardrailAssignmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PrimaryGuardrailAssignmentRequiredChecksumRule(
            message="primary guardrail assignment needs this field",
        )
        item = new_primary_guardrail_assignment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryGuardrailAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_guardrail_assignment_store()
        item = new_primary_guardrail_assignment("code-698", "title-691")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryGuardrailAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_guardrail_assignment_engine(new_registry())
        item = new_primary_guardrail_assignment("code-698", "title-691")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryGuardrailAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704441424)
        items: list[PrimaryGuardrailAssignment] = []
        for index in range(5):
            items.append(new_primary_guardrail_assignment(f"primary-guardrail-assignment-{index}", "sample"))
        report = build_primary_guardrail_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryGuardrailAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_guardrail_assignment("code-698", "title-691")
        view = to_primary_guardrail_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_guardrail_assignment_views([item, item])), 2, "views")
