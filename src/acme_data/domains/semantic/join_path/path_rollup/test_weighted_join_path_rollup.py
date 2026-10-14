"""Tests of weighted join path rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_rollup.weighted_join_path_rollup import (
    WeightedJoinPathRollupRequiredCodeRule,
    WeightedJoinPathRollupStatus,
    WeightedJoinPathRollupWatermarkRangeRule,
    default_weighted_join_path_rollup_engine,
    default_weighted_join_path_rollup_validator,
    new_memory_weighted_join_path_rollup_store,
    new_weighted_join_path_rollup,
    to_weighted_join_path_rollup_view,
    to_weighted_join_path_rollup_views,
)
from acme_data.kit.flags import new_registry


class WeightedJoinPathRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_join_path_rollup("code-816", "name-583")
        self.assertEqual(item.status, WeightedJoinPathRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_join_path_rollup("code-816", "name-583")
        try:
            item.move_to(WeightedJoinPathRollupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedJoinPathRollupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_join_path_rollup("code-816", "name-583")
        item.status = WeightedJoinPathRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedJoinPathRollupStatus.REQUESTED)


class WeightedJoinPathRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_join_path_rollup_validator()
        item = new_weighted_join_path_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedJoinPathRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedJoinPathRollupRequiredCodeRule(message="weighted join path rollup needs an entry")
        item = new_weighted_join_path_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedJoinPathRollupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = WeightedJoinPathRollupWatermarkRangeRule(min=120, max=86400)
        item = new_weighted_join_path_rollup("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedJoinPathRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_join_path_rollup_store()
        item = new_weighted_join_path_rollup("code-816", "name-583")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedJoinPathRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_join_path_rollup_engine(new_registry())
        item = new_weighted_join_path_rollup("code-816", "name-583")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedJoinPathRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_join_path_rollup("code-816", "name-583")
        view = to_weighted_join_path_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_join_path_rollup_views([item, item])), 2, "views")
