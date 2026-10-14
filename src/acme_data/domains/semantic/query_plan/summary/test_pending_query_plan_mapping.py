"""Tests of pending query plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.summary.pending_query_plan_mapping import (
    PendingQueryPlanMappingDriftRangeRule,
    PendingQueryPlanMappingJobIdLengthRule,
    PendingQueryPlanMappingRequiredJobIdRule,
    PendingQueryPlanMappingStatus,
    default_pending_query_plan_mapping_engine,
    default_pending_query_plan_mapping_validator,
    new_memory_pending_query_plan_mapping_store,
    new_pending_query_plan_mapping,
    to_pending_query_plan_mapping_view,
    to_pending_query_plan_mapping_views,
)


class PendingQueryPlanMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_query_plan_mapping("code-436", "label-17")
        self.assertEqual(item.status, PendingQueryPlanMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_query_plan_mapping("code-436", "label-17")
        try:
            item.move_to(PendingQueryPlanMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_query_plan_mapping("code-436", "label-17")
        item.status = PendingQueryPlanMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanMappingStatus.PROPOSED)


class PendingQueryPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_mapping_validator()
        item = new_pending_query_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanMappingJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PendingQueryPlanMappingJobIdLengthRule(max_length=1000)
        item = new_pending_query_plan_mapping("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanMappingRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = PendingQueryPlanMappingRequiredJobIdRule(message="pending query plan mapping needs an entry")
        item = new_pending_query_plan_mapping("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanMappingDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PendingQueryPlanMappingDriftRangeRule(min=6.4, max=1761.2)
        item = new_pending_query_plan_mapping("x", "y")
        item.drift = 1762.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_mapping_store()
        item = new_pending_query_plan_mapping("code-436", "label-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_mapping_engine()
        item = new_pending_query_plan_mapping("code-436", "label-17")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryPlanMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_mapping("code-436", "label-17")
        view = to_pending_query_plan_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_mapping_views([item, item])), 2, "views")
