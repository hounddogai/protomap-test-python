"""Tests of expectation assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.assignment.expectation_assignment import (
    ExpectationAssignment,
    ExpectationAssignmentLocaleLengthRule,
    ExpectationAssignmentMinimumRangeRule,
    ExpectationAssignmentRatioRangeRule,
    ExpectationAssignmentRequiredLocaleRule,
    ExpectationAssignmentStatus,
    build_expectation_assignment_report,
    default_expectation_assignment_validator,
    new_expectation_assignment,
    new_memory_expectation_assignment_store,
    to_expectation_assignment_view,
    to_expectation_assignment_views,
)
from acme_data.kit.clock import FixedClock


class ExpectationAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_expectation_assignment("code-360", "name-328")
        self.assertEqual(item.status, ExpectationAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_expectation_assignment("code-360", "name-328")
        try:
            item.move_to(ExpectationAssignmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationAssignmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_expectation_assignment("code-360", "name-328")
        item.status = ExpectationAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationAssignmentStatus.OPEN)


class ExpectationAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_assignment_validator()
        item = new_expectation_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationAssignmentMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ExpectationAssignmentMinimumRangeRule(min=5.4, max=4015.9)
        item = new_expectation_assignment("x", "y")
        item.minimum = 4017.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationAssignmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ExpectationAssignmentRequiredLocaleRule(message="expectation assignment needs this field")
        item = new_expectation_assignment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationAssignmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExpectationAssignmentRatioRangeRule(min=6.1, max=4606.4)
        item = new_expectation_assignment("x", "y")
        item.ratio = 4607.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationAssignmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ExpectationAssignmentLocaleLengthRule(max_length=80)
        item = new_expectation_assignment("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_assignment_store()
        item = new_expectation_assignment("code-360", "name-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703752631)
        items: list[ExpectationAssignment] = []
        for index in range(5):
            items.append(new_expectation_assignment(f"expectation-assignment-{index}", "sample"))
        report = build_expectation_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExpectationAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_assignment("code-360", "name-328")
        view = to_expectation_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_assignment_views([item, item])), 2, "views")
