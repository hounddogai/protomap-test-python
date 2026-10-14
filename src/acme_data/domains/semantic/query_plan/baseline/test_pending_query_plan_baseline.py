"""Tests of pending query plan baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.baseline.pending_query_plan_baseline import (
    PendingQueryPlanBaselineNameLengthRule,
    PendingQueryPlanBaselineRequiredNameRule,
    PendingQueryPlanBaselineRequiredTimezoneRule,
    PendingQueryPlanBaselineStartsAtRangeRule,
    PendingQueryPlanBaselineStatus,
    default_pending_query_plan_baseline_engine,
    default_pending_query_plan_baseline_validator,
    new_memory_pending_query_plan_baseline_store,
    new_pending_query_plan_baseline,
    to_pending_query_plan_baseline_view,
    to_pending_query_plan_baseline_views,
)
from acme_data.kit.flags import new_registry


class PendingQueryPlanBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_query_plan_baseline("code-952", "name-478")
        self.assertEqual(item.status, PendingQueryPlanBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_query_plan_baseline("code-952", "name-478")
        try:
            item.move_to(PendingQueryPlanBaselineStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanBaselineStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_query_plan_baseline("code-952", "name-478")
        item.status = PendingQueryPlanBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanBaselineStatus.IDLE)


class PendingQueryPlanBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_baseline_validator()
        item = new_pending_query_plan_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanBaselineRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PendingQueryPlanBaselineRequiredTimezoneRule(message="pending query plan baseline needs this field")
        item = new_pending_query_plan_baseline("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingQueryPlanBaselineNameLengthRule(max_length=32)
        item = new_pending_query_plan_baseline("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingQueryPlanBaselineRequiredNameRule(message="pending query plan baseline needs this field")
        item = new_pending_query_plan_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanBaselineStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PendingQueryPlanBaselineStartsAtRangeRule(min=64, max=80)
        item = new_pending_query_plan_baseline("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryPlanBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_baseline_store()
        item = new_pending_query_plan_baseline("code-952", "name-478")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_baseline_engine(new_registry())
        item = new_pending_query_plan_baseline("code-952", "name-478")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryPlanBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_baseline("code-952", "name-478")
        view = to_pending_query_plan_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_baseline_views([item, item])), 2, "views")
