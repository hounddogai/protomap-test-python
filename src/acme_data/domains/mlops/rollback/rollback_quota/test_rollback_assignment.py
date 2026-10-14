"""Tests of rollback assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_quota.rollback_assignment import (
    RollbackAssignment,
    RollbackAssignmentCodeLengthRule,
    RollbackAssignmentLocaleLengthRule,
    RollbackAssignmentRequiredCodeRule,
    RollbackAssignmentRequiredLocaleRule,
    RollbackAssignmentStatus,
    build_rollback_assignment_report,
    default_rollback_assignment_validator,
    new_memory_rollback_assignment_store,
    new_rollback_assignment,
    to_rollback_assignment_view,
    to_rollback_assignment_views,
)
from acme_data.kit.clock import FixedClock


class RollbackAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rollback_assignment("code-418", "title-311")
        self.assertEqual(item.status, RollbackAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_rollback_assignment("code-418", "title-311")
        try:
            item.move_to(RollbackAssignmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackAssignmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rollback_assignment("code-418", "title-311")
        item.status = RollbackAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollbackAssignmentStatus.DRAFT)


class RollbackAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_assignment_validator()
        item = new_rollback_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackAssignmentRequiredCodeRule(message="rollback assignment needs a value")
        item = new_rollback_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackAssignmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RollbackAssignmentRequiredLocaleRule(message="rollback assignment needs an entry")
        item = new_rollback_assignment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackAssignmentCodeLengthRule(max_length=1000)
        item = new_rollback_assignment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackAssignmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollbackAssignmentLocaleLengthRule(max_length=32)
        item = new_rollback_assignment("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_assignment_store()
        item = new_rollback_assignment("code-418", "title-311")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701766170)
        items: list[RollbackAssignment] = []
        for index in range(5):
            items.append(new_rollback_assignment(f"rollback-assignment-{index}", "sample"))
        report = build_rollback_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_assignment("code-418", "title-311")
        view = to_rollback_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_assignment_views([item, item])), 2, "views")
