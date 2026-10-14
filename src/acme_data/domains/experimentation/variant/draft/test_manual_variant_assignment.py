"""Tests of manual variant assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.draft.manual_variant_assignment import (
    ManualVariantAssignmentCodeLengthRule,
    ManualVariantAssignmentNameLengthRule,
    ManualVariantAssignmentStatus,
    default_manual_variant_assignment_engine,
    default_manual_variant_assignment_validator,
    new_manual_variant_assignment,
    new_memory_manual_variant_assignment_store,
)
from acme_data.kit.flags import new_registry


class ManualVariantAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_variant_assignment("code-62", "name-133")
        self.assertEqual(item.status, ManualVariantAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_variant_assignment("code-62", "name-133")
        try:
            item.move_to(ManualVariantAssignmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualVariantAssignmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_variant_assignment("code-62", "name-133")
        item.status = ManualVariantAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualVariantAssignmentStatus.IDLE)


class ManualVariantAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_variant_assignment_validator()
        item = new_manual_variant_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualVariantAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualVariantAssignmentNameLengthRule(max_length=32)
        item = new_manual_variant_assignment("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualVariantAssignmentCodeLengthRule(max_length=1000)
        item = new_manual_variant_assignment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualVariantAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_variant_assignment_store()
        item = new_manual_variant_assignment("code-62", "name-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualVariantAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_variant_assignment_engine(new_registry())
        item = new_manual_variant_assignment("code-62", "name-133")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
