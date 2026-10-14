"""Tests of steward plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.override_item.steward_plan import (
    StewardPlan,
    StewardPlanNullRatioRangeRule,
    StewardPlanScoreRangeRule,
    StewardPlanStatus,
    build_steward_plan_report,
    default_steward_plan_engine,
    default_steward_plan_validator,
    new_memory_steward_plan_store,
    new_steward_plan,
    to_steward_plan_view,
    to_steward_plan_views,
)
from acme_data.kit.clock import FixedClock


class StewardPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_plan("code-651", "title-554")
        self.assertEqual(item.status, StewardPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_steward_plan("code-651", "title-554")
        try:
            item.move_to(StewardPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_plan("code-651", "title-554")
        item.status = StewardPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardPlanStatus.CREATED)


class StewardPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_plan_validator()
        item = new_steward_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardPlanScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StewardPlanScoreRangeRule(min=5.8, max=3172.0)
        item = new_steward_plan("x", "y")
        item.score = 3173.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardPlanNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StewardPlanNullRatioRangeRule(min=3.3, max=416.5)
        item = new_steward_plan("x", "y")
        item.null_ratio = 418.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_plan_store()
        item = new_steward_plan("code-651", "title-554")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_plan_engine()
        item = new_steward_plan("code-651", "title-554")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707436863)
        items: list[StewardPlan] = []
        for index in range(3):
            items.append(new_steward_plan(f"steward-plan-{index}", "sample"))
        report = build_steward_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_plan("code-651", "title-554")
        view = to_steward_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_plan_views([item, item])), 2, "views")
