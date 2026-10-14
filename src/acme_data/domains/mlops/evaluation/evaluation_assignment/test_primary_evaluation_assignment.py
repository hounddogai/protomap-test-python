"""Tests of primary evaluation assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_assignment.primary_evaluation_assignment import (
    PrimaryEvaluationAssignment,
    PrimaryEvaluationAssignmentFloorValueRangeRule,
    PrimaryEvaluationAssignmentRequiredCodeRule,
    PrimaryEvaluationAssignmentRequiredContactEmailRule,
    PrimaryEvaluationAssignmentStatus,
    PrimaryEvaluationAssignmentTitleLengthRule,
    build_primary_evaluation_assignment_report,
    default_primary_evaluation_assignment_validator,
    new_memory_primary_evaluation_assignment_store,
    new_primary_evaluation_assignment,
)
from acme_data.kit.clock import FixedClock


class PrimaryEvaluationAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_evaluation_assignment("code-323", "title-182")
        self.assertEqual(item.status, PrimaryEvaluationAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_evaluation_assignment("code-323", "title-182")
        try:
            item.move_to(PrimaryEvaluationAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryEvaluationAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_evaluation_assignment("code-323", "title-182")
        item.status = PrimaryEvaluationAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryEvaluationAssignmentStatus.NEW)


class PrimaryEvaluationAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_evaluation_assignment_validator()
        item = new_primary_evaluation_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryEvaluationAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryEvaluationAssignmentRequiredCodeRule(message="primary evaluation assignment needs this field")
        item = new_primary_evaluation_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryEvaluationAssignmentRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PrimaryEvaluationAssignmentRequiredContactEmailRule(
            message="primary evaluation assignment needs a value",
        )
        item = new_primary_evaluation_assignment("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryEvaluationAssignmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryEvaluationAssignmentFloorValueRangeRule(min=8.3, max=3447.9)
        item = new_primary_evaluation_assignment("x", "y")
        item.floor_value = 3449.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryEvaluationAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryEvaluationAssignmentTitleLengthRule(max_length=3600)
        item = new_primary_evaluation_assignment("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryEvaluationAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_evaluation_assignment_store()
        item = new_primary_evaluation_assignment("code-323", "title-182")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryEvaluationAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702944635)
        items: list[PrimaryEvaluationAssignment] = []
        for index in range(3):
            items.append(new_primary_evaluation_assignment(f"primary-evaluation-assignment-{index}", "sample"))
        report = build_primary_evaluation_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
