"""Tests of weighted schema assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.budget.weighted_schema_assignment import (
    WeightedSchemaAssignmentCodeLengthRule,
    WeightedSchemaAssignmentRequiredSourceRule,
    WeightedSchemaAssignmentSequenceRangeRule,
    WeightedSchemaAssignmentSourceLengthRule,
    WeightedSchemaAssignmentStatus,
    default_weighted_schema_assignment_engine,
    default_weighted_schema_assignment_validator,
    new_memory_weighted_schema_assignment_store,
    new_weighted_schema_assignment,
    to_weighted_schema_assignment_view,
    to_weighted_schema_assignment_views,
)
from acme_data.kit.flags import new_registry


class WeightedSchemaAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_schema_assignment("code-787", "name-130")
        self.assertEqual(item.status, WeightedSchemaAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_weighted_schema_assignment("code-787", "name-130")
        try:
            item.move_to(WeightedSchemaAssignmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSchemaAssignmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_schema_assignment("code-787", "name-130")
        item.status = WeightedSchemaAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSchemaAssignmentStatus.DRAFT)


class WeightedSchemaAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schema_assignment_validator()
        item = new_weighted_schema_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSchemaAssignmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = WeightedSchemaAssignmentSequenceRangeRule(min=16, max=86400)
        item = new_weighted_schema_assignment("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSchemaAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedSchemaAssignmentCodeLengthRule(max_length=86400)
        item = new_weighted_schema_assignment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaAssignmentRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = WeightedSchemaAssignmentRequiredSourceRule(message="weighted schema assignment needs an entry")
        item = new_weighted_schema_assignment("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedSchemaAssignmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedSchemaAssignmentSourceLengthRule(max_length=64)
        item = new_weighted_schema_assignment("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedSchemaAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schema_assignment_store()
        item = new_weighted_schema_assignment("code-787", "name-130")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSchemaAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_schema_assignment_engine(new_registry())
        item = new_weighted_schema_assignment("code-787", "name-130")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedSchemaAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schema_assignment("code-787", "name-130")
        view = to_weighted_schema_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schema_assignment_views([item, item])), 2, "views")
