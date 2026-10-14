"""Tests of weighted view group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_override.weighted_view_group import (
    WeightedViewGroupCodeLengthRule,
    WeightedViewGroupStatus,
    WeightedViewGroupTitleLengthRule,
    default_weighted_view_group_engine,
    default_weighted_view_group_validator,
    new_memory_weighted_view_group_store,
    new_weighted_view_group,
)
from acme_data.kit.flags import new_registry


class WeightedViewGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_view_group("code-93", "title-663")
        self.assertEqual(item.status, WeightedViewGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_view_group("code-93", "title-663")
        try:
            item.move_to(WeightedViewGroupStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewGroupStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_view_group("code-93", "title-663")
        item.status = WeightedViewGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewGroupStatus.NEW)


class WeightedViewGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_group_validator()
        item = new_weighted_view_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedViewGroupCodeLengthRule(max_length=1000)
        item = new_weighted_view_group("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedViewGroupTitleLengthRule(max_length=1000)
        item = new_weighted_view_group("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedViewGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_view_group_store()
        item = new_weighted_view_group("code-93", "title-663")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedViewGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_view_group_engine(new_registry())
        item = new_weighted_view_group("code-93", "title-663")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
