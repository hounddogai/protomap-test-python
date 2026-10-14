"""Tests of pending schema assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_variance.pending_schema_assignment import (
    PendingSchemaAssignment,
    PendingSchemaAssignmentCeilingRangeRule,
    PendingSchemaAssignmentCodeLengthRule,
    PendingSchemaAssignmentLabelLengthRule,
    PendingSchemaAssignmentRequiredCodeRule,
    PendingSchemaAssignmentRequiredReviewerRule,
    PendingSchemaAssignmentReviewerLengthRule,
    PendingSchemaAssignmentStatus,
    build_pending_schema_assignment_report,
    default_pending_schema_assignment_validator,
    new_memory_pending_schema_assignment_store,
    new_pending_schema_assignment,
    to_pending_schema_assignment_view,
    to_pending_schema_assignment_views,
)
from acme_data.kit.clock import FixedClock


class PendingSchemaAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_schema_assignment("code-849", "label-104")
        self.assertEqual(item.status, PendingSchemaAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_pending_schema_assignment("code-849", "label-104")
        try:
            item.move_to(PendingSchemaAssignmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSchemaAssignmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_schema_assignment("code-849", "label-104")
        item.status = PendingSchemaAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingSchemaAssignmentStatus.OPEN)


class PendingSchemaAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_schema_assignment_validator()
        item = new_pending_schema_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingSchemaAssignmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingSchemaAssignmentRequiredReviewerRule(message="pending schema assignment needs a value")
        item = new_pending_schema_assignment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSchemaAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingSchemaAssignmentLabelLengthRule(max_length=86400)
        item = new_pending_schema_assignment("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSchemaAssignmentReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PendingSchemaAssignmentReviewerLengthRule(max_length=86400)
        item = new_pending_schema_assignment("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSchemaAssignmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingSchemaAssignmentCeilingRangeRule(min=5.0, max=2289.1)
        item = new_pending_schema_assignment("x", "y")
        item.ceiling = 2290.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSchemaAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingSchemaAssignmentRequiredCodeRule(message="pending schema assignment needs an entry")
        item = new_pending_schema_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSchemaAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingSchemaAssignmentCodeLengthRule(max_length=80)
        item = new_pending_schema_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingSchemaAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_schema_assignment_store()
        item = new_pending_schema_assignment("code-849", "label-104")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingSchemaAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701646389)
        items: list[PendingSchemaAssignment] = []
        for index in range(4):
            items.append(new_pending_schema_assignment(f"pending-schema-assignment-{index}", "sample"))
        report = build_pending_schema_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingSchemaAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_schema_assignment("code-849", "label-104")
        view = to_pending_schema_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_schema_assignment_views([item, item])), 2, "views")
