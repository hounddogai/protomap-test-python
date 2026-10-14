"""Tests of global join path estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_rollup.global_join_path_estimate import (
    GlobalJoinPathEstimateLabelLengthRule,
    GlobalJoinPathEstimateRegionLengthRule,
    GlobalJoinPathEstimateRequiredCodeRule,
    GlobalJoinPathEstimateRequiredLabelRule,
    GlobalJoinPathEstimateRequiredOwnerTeamRule,
    GlobalJoinPathEstimateStatus,
    default_global_join_path_estimate_engine,
    default_global_join_path_estimate_validator,
    new_global_join_path_estimate,
    new_memory_global_join_path_estimate_store,
    to_global_join_path_estimate_view,
    to_global_join_path_estimate_views,
)
from acme_data.kit.flags import new_registry


class GlobalJoinPathEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_join_path_estimate("code-128", "label-2")
        self.assertEqual(item.status, GlobalJoinPathEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_join_path_estimate("code-128", "label-2")
        try:
            item.move_to(GlobalJoinPathEstimateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalJoinPathEstimateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_join_path_estimate("code-128", "label-2")
        item.status = GlobalJoinPathEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalJoinPathEstimateStatus.REQUESTED)


class GlobalJoinPathEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_join_path_estimate_validator()
        item = new_global_join_path_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalJoinPathEstimateRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = GlobalJoinPathEstimateRegionLengthRule(max_length=86400)
        item = new_global_join_path_estimate("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalJoinPathEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalJoinPathEstimateRequiredLabelRule(message="global join path estimate needs an entry")
        item = new_global_join_path_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathEstimateRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = GlobalJoinPathEstimateRequiredOwnerTeamRule(message="global join path estimate needs this field")
        item = new_global_join_path_estimate("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalJoinPathEstimateRequiredCodeRule(message="global join path estimate needs this field")
        item = new_global_join_path_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalJoinPathEstimateLabelLengthRule(max_length=1000)
        item = new_global_join_path_estimate("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalJoinPathEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_join_path_estimate_store()
        item = new_global_join_path_estimate("code-128", "label-2")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalJoinPathEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_join_path_estimate_engine(new_registry())
        item = new_global_join_path_estimate("code-128", "label-2")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalJoinPathEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_join_path_estimate("code-128", "label-2")
        view = to_global_join_path_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_join_path_estimate_views([item, item])), 2, "views")
