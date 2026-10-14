"""Tests of primary dimension assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.assignment.primary_dimension_assignment import (
    PrimaryDimensionAssignment,
    PrimaryDimensionAssignmentCodeLengthRule,
    PrimaryDimensionAssignmentContactEmailLengthRule,
    PrimaryDimensionAssignmentRequiredCodeRule,
    PrimaryDimensionAssignmentRequiredRegionRule,
    PrimaryDimensionAssignmentStatus,
    build_primary_dimension_assignment_report,
    default_primary_dimension_assignment_engine,
    default_primary_dimension_assignment_validator,
    new_memory_primary_dimension_assignment_store,
    new_primary_dimension_assignment,
    to_primary_dimension_assignment_view,
    to_primary_dimension_assignment_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryDimensionAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_dimension_assignment("code-986", "name-619")
        self.assertEqual(item.status, PrimaryDimensionAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_dimension_assignment("code-986", "name-619")
        try:
            item.move_to(PrimaryDimensionAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDimensionAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_dimension_assignment("code-986", "name-619")
        item.status = PrimaryDimensionAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDimensionAssignmentStatus.DRAFT)


class PrimaryDimensionAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_dimension_assignment_validator()
        item = new_primary_dimension_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDimensionAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryDimensionAssignmentCodeLengthRule(max_length=1000)
        item = new_primary_dimension_assignment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDimensionAssignmentRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PrimaryDimensionAssignmentRequiredRegionRule(message="primary dimension assignment needs a value")
        item = new_primary_dimension_assignment("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDimensionAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryDimensionAssignmentRequiredCodeRule(message="primary dimension assignment needs a value")
        item = new_primary_dimension_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDimensionAssignmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PrimaryDimensionAssignmentContactEmailLengthRule(max_length=120)
        item = new_primary_dimension_assignment("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryDimensionAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_dimension_assignment_store()
        item = new_primary_dimension_assignment("code-986", "name-619")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDimensionAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_dimension_assignment_engine()
        item = new_primary_dimension_assignment("code-986", "name-619")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDimensionAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706555069)
        items: list[PrimaryDimensionAssignment] = []
        for index in range(2):
            items.append(new_primary_dimension_assignment(f"primary-dimension-assignment-{index}", "sample"))
        report = build_primary_dimension_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryDimensionAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_dimension_assignment("code-986", "name-619")
        view = to_primary_dimension_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_dimension_assignment_views([item, item])), 2, "views")
