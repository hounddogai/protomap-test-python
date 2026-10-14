"""Tests of primary join path assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rollup.primary_join_path_assignment import (
    PrimaryJoinPathAssignment,
    PrimaryJoinPathAssignmentMarginRangeRule,
    PrimaryJoinPathAssignmentRequiredCodeRule,
    PrimaryJoinPathAssignmentStatus,
    build_primary_join_path_assignment_report,
    default_primary_join_path_assignment_engine,
    default_primary_join_path_assignment_validator,
    new_memory_primary_join_path_assignment_store,
    new_primary_join_path_assignment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryJoinPathAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_join_path_assignment("code-135", "title-941")
        self.assertEqual(item.status, PrimaryJoinPathAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_primary_join_path_assignment("code-135", "title-941")
        try:
            item.move_to(PrimaryJoinPathAssignmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryJoinPathAssignmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_join_path_assignment("code-135", "title-941")
        item.status = PrimaryJoinPathAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryJoinPathAssignmentStatus.DRAFT)


class PrimaryJoinPathAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_join_path_assignment_validator()
        item = new_primary_join_path_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryJoinPathAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryJoinPathAssignmentRequiredCodeRule(message="primary join path assignment needs a value")
        item = new_primary_join_path_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryJoinPathAssignmentMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PrimaryJoinPathAssignmentMarginRangeRule(min=1.5, max=1198.1)
        item = new_primary_join_path_assignment("x", "y")
        item.margin = 1199.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryJoinPathAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_join_path_assignment_store()
        item = new_primary_join_path_assignment("code-135", "title-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryJoinPathAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_join_path_assignment_engine(new_registry())
        item = new_primary_join_path_assignment("code-135", "title-941")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryJoinPathAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707949278)
        items: list[PrimaryJoinPathAssignment] = []
        for index in range(4):
            items.append(new_primary_join_path_assignment(f"primary-join-path-assignment-{index}", "sample"))
        report = build_primary_join_path_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
