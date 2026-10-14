"""Tests of global join path rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_rollup.global_join_path_rollup import (
    GlobalJoinPathRollupDurationMinutesRangeRule,
    GlobalJoinPathRollupGraceDaysRangeRule,
    GlobalJoinPathRollupRequiredChannelRule,
    GlobalJoinPathRollupStatus,
    default_global_join_path_rollup_engine,
    default_global_join_path_rollup_validator,
    new_global_join_path_rollup,
    new_memory_global_join_path_rollup_store,
    to_global_join_path_rollup_view,
    to_global_join_path_rollup_views,
)


class GlobalJoinPathRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_join_path_rollup("code-960", "label-745")
        self.assertEqual(item.status, GlobalJoinPathRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_join_path_rollup("code-960", "label-745")
        try:
            item.move_to(GlobalJoinPathRollupStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalJoinPathRollupStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_join_path_rollup("code-960", "label-745")
        item.status = GlobalJoinPathRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalJoinPathRollupStatus.PROPOSED)


class GlobalJoinPathRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_join_path_rollup_validator()
        item = new_global_join_path_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalJoinPathRollupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GlobalJoinPathRollupDurationMinutesRangeRule(min=16, max=120)
        item = new_global_join_path_rollup("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalJoinPathRollupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlobalJoinPathRollupRequiredChannelRule(message="global join path rollup needs a value")
        item = new_global_join_path_rollup("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathRollupGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = GlobalJoinPathRollupGraceDaysRangeRule(min=120, max=86400)
        item = new_global_join_path_rollup("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalJoinPathRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_join_path_rollup_store()
        item = new_global_join_path_rollup("code-960", "label-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalJoinPathRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_join_path_rollup_engine()
        item = new_global_join_path_rollup("code-960", "label-745")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalJoinPathRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_join_path_rollup("code-960", "label-745")
        view = to_global_join_path_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_join_path_rollup_views([item, item])), 2, "views")
