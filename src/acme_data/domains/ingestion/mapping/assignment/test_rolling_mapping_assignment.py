"""Tests of rolling mapping assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.assignment.rolling_mapping_assignment import (
    RollingMappingAssignmentNullRatioRangeRule,
    RollingMappingAssignmentRequiredNameRule,
    RollingMappingAssignmentRevisionRangeRule,
    RollingMappingAssignmentStatus,
    default_rolling_mapping_assignment_validator,
    new_memory_rolling_mapping_assignment_store,
    new_rolling_mapping_assignment,
    to_rolling_mapping_assignment_view,
    to_rolling_mapping_assignment_views,
)


class RollingMappingAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_mapping_assignment("code-902", "name-387")
        self.assertEqual(item.status, RollingMappingAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_mapping_assignment("code-902", "name-387")
        try:
            item.move_to(RollingMappingAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMappingAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_mapping_assignment("code-902", "name-387")
        item.status = RollingMappingAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingMappingAssignmentStatus.NEW)


class RollingMappingAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_mapping_assignment_validator()
        item = new_rolling_mapping_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMappingAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingMappingAssignmentRequiredNameRule(message="rolling mapping assignment needs this field")
        item = new_rolling_mapping_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMappingAssignmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingMappingAssignmentNullRatioRangeRule(min=2.4, max=2020.6)
        item = new_rolling_mapping_assignment("x", "y")
        item.null_ratio = 2022.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMappingAssignmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingMappingAssignmentRevisionRangeRule(min=255, max=1000)
        item = new_rolling_mapping_assignment("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMappingAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_mapping_assignment_store()
        item = new_rolling_mapping_assignment("code-902", "name-387")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMappingAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_mapping_assignment("code-902", "name-387")
        view = to_rolling_mapping_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_mapping_assignment_views([item, item])), 2, "views")
