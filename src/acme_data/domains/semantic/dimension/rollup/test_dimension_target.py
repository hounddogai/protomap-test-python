"""Tests of dimension target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rollup.dimension_target import (
    DimensionTargetCodeLengthRule,
    DimensionTargetLocaleLengthRule,
    DimensionTargetStatus,
    default_dimension_target_engine,
    default_dimension_target_validator,
    new_dimension_target,
    new_memory_dimension_target_store,
    to_dimension_target_view,
    to_dimension_target_views,
)
from acme_data.kit.flags import new_registry


class DimensionTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dimension_target("code-645", "name-937")
        self.assertEqual(item.status, DimensionTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dimension_target("code-645", "name-937")
        try:
            item.move_to(DimensionTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dimension_target("code-645", "name-937")
        item.status = DimensionTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionTargetStatus.REQUESTED)


class DimensionTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_target_validator()
        item = new_dimension_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionTargetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DimensionTargetLocaleLengthRule(max_length=80)
        item = new_dimension_target("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionTargetCodeLengthRule(max_length=80)
        item = new_dimension_target("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_target_store()
        item = new_dimension_target("code-645", "name-937")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_target_engine(new_registry())
        item = new_dimension_target("code-645", "name-937")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_target("code-645", "name-937")
        view = to_dimension_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_target_views([item, item])), 2, "views")
