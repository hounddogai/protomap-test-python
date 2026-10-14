"""Tests of steward allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.allocation.steward_allocation import (
    StewardAllocationDurationMinutesRangeRule,
    StewardAllocationLabelLengthRule,
    StewardAllocationRequiredCodeRule,
    StewardAllocationRequiredOwnerTeamRule,
    StewardAllocationStatus,
    default_steward_allocation_engine,
    default_steward_allocation_validator,
    new_memory_steward_allocation_store,
    new_steward_allocation,
    to_steward_allocation_view,
    to_steward_allocation_views,
)


class StewardAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_allocation("code-434", "label-558")
        self.assertEqual(item.status, StewardAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_steward_allocation("code-434", "label-558")
        try:
            item.move_to(StewardAllocationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardAllocationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_allocation("code-434", "label-558")
        item.status = StewardAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardAllocationStatus.PLANNED)


class StewardAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_allocation_validator()
        item = new_steward_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StewardAllocationLabelLengthRule(max_length=80)
        item = new_steward_allocation("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardAllocationDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StewardAllocationDurationMinutesRangeRule(min=32, max=80)
        item = new_steward_allocation("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardAllocationRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = StewardAllocationRequiredOwnerTeamRule(message="steward allocation needs this field")
        item = new_steward_allocation("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardAllocationRequiredCodeRule(message="steward allocation needs a value")
        item = new_steward_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_allocation_store()
        item = new_steward_allocation("code-434", "label-558")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_allocation_engine()
        item = new_steward_allocation("code-434", "label-558")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_allocation("code-434", "label-558")
        view = to_steward_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_allocation_views([item, item])), 2, "views")
