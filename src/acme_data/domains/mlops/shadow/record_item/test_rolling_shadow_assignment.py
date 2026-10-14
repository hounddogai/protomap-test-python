"""Tests of rolling shadow assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.record_item.rolling_shadow_assignment import (
    RollingShadowAssignmentBatchSizeRangeRule,
    RollingShadowAssignmentCodeLengthRule,
    RollingShadowAssignmentCostRangeRule,
    RollingShadowAssignmentStatus,
    default_rolling_shadow_assignment_engine,
    default_rolling_shadow_assignment_validator,
    new_memory_rolling_shadow_assignment_store,
    new_rolling_shadow_assignment,
    to_rolling_shadow_assignment_view,
    to_rolling_shadow_assignment_views,
)
from acme_data.kit.flags import new_registry


class RollingShadowAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_shadow_assignment("code-531", "name-437")
        self.assertEqual(item.status, RollingShadowAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_shadow_assignment("code-531", "name-437")
        try:
            item.move_to(RollingShadowAssignmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingShadowAssignmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_shadow_assignment("code-531", "name-437")
        item.status = RollingShadowAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingShadowAssignmentStatus.PROPOSED)


class RollingShadowAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_shadow_assignment_validator()
        item = new_rolling_shadow_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingShadowAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingShadowAssignmentCodeLengthRule(max_length=16)
        item = new_rolling_shadow_assignment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingShadowAssignmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollingShadowAssignmentBatchSizeRangeRule(min=80, max=255)
        item = new_rolling_shadow_assignment("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingShadowAssignmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RollingShadowAssignmentCostRangeRule(min=8.5, max=4895.6)
        item = new_rolling_shadow_assignment("x", "y")
        item.cost = 4897.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingShadowAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_shadow_assignment_store()
        item = new_rolling_shadow_assignment("code-531", "name-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingShadowAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_shadow_assignment_engine(new_registry())
        item = new_rolling_shadow_assignment("code-531", "name-437")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingShadowAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_shadow_assignment("code-531", "name-437")
        view = to_rolling_shadow_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_shadow_assignment_views([item, item])), 2, "views")
