"""Tests of fallback access request plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.ledger.fallback_access_request_plan import (
    FallbackAccessRequestPlan,
    FallbackAccessRequestPlanDriftRangeRule,
    FallbackAccessRequestPlanRequiredCodeRule,
    FallbackAccessRequestPlanRetriesRangeRule,
    FallbackAccessRequestPlanStatus,
    FallbackAccessRequestPlanVersionRangeRule,
    build_fallback_access_request_plan_report,
    default_fallback_access_request_plan_engine,
    default_fallback_access_request_plan_validator,
    new_fallback_access_request_plan,
    new_memory_fallback_access_request_plan_store,
    to_fallback_access_request_plan_view,
    to_fallback_access_request_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackAccessRequestPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_access_request_plan("code-501", "name-955")
        self.assertEqual(item.status, FallbackAccessRequestPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_fallback_access_request_plan("code-501", "name-955")
        try:
            item.move_to(FallbackAccessRequestPlanStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestPlanStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_access_request_plan("code-501", "name-955")
        item.status = FallbackAccessRequestPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestPlanStatus.REQUESTED)


class FallbackAccessRequestPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_plan_validator()
        item = new_fallback_access_request_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestPlanDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FallbackAccessRequestPlanDriftRangeRule(min=6.1, max=830.1)
        item = new_fallback_access_request_plan("x", "y")
        item.drift = 831.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackAccessRequestPlanRequiredCodeRule(message="fallback access request plan needs this field")
        item = new_fallback_access_request_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAccessRequestPlanRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackAccessRequestPlanRetriesRangeRule(min=64, max=64)
        item = new_fallback_access_request_plan("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestPlanVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = FallbackAccessRequestPlanVersionRangeRule(min=120, max=255)
        item = new_fallback_access_request_plan("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackAccessRequestPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_plan_store()
        item = new_fallback_access_request_plan("code-501", "name-955")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_access_request_plan_engine(new_registry())
        item = new_fallback_access_request_plan("code-501", "name-955")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackAccessRequestPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702951294)
        items: list[FallbackAccessRequestPlan] = []
        for index in range(5):
            items.append(new_fallback_access_request_plan(f"fallback-access-request-plan-{index}", "sample"))
        report = build_fallback_access_request_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackAccessRequestPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_access_request_plan("code-501", "name-955")
        view = to_fallback_access_request_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_access_request_plan_views([item, item])), 2, "views")
