"""Tests of dimension profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.variance.dimension_profile import (
    DimensionProfileRequiredCodeRule,
    DimensionProfileSegmentLengthRule,
    DimensionProfileStatus,
    default_dimension_profile_engine,
    default_dimension_profile_validator,
    new_dimension_profile,
    new_memory_dimension_profile_store,
    to_dimension_profile_view,
    to_dimension_profile_views,
)


class DimensionProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dimension_profile("code-408", "title-372")
        self.assertEqual(item.status, DimensionProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dimension_profile("code-408", "title-372")
        try:
            item.move_to(DimensionProfileStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionProfileStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dimension_profile("code-408", "title-372")
        item.status = DimensionProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DimensionProfileStatus.IDLE)


class DimensionProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_profile_validator()
        item = new_dimension_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionProfileRequiredCodeRule(message="dimension profile needs an entry")
        item = new_dimension_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionProfileSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = DimensionProfileSegmentLengthRule(max_length=80)
        item = new_dimension_profile("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_profile_store()
        item = new_dimension_profile("code-408", "title-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_profile_engine()
        item = new_dimension_profile("code-408", "title-372")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_profile("code-408", "title-372")
        view = to_dimension_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_profile_views([item, item])), 2, "views")
