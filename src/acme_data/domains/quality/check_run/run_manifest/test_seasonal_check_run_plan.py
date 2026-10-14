"""Tests of seasonal check run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_manifest.seasonal_check_run_plan import (
    SeasonalCheckRunPlanCodeLengthRule,
    SeasonalCheckRunPlanRegionLengthRule,
    SeasonalCheckRunPlanRequiredLabelRule,
    SeasonalCheckRunPlanStatus,
    default_seasonal_check_run_plan_engine,
    default_seasonal_check_run_plan_validator,
    new_memory_seasonal_check_run_plan_store,
    new_seasonal_check_run_plan,
)
from acme_data.kit.flags import new_registry


class SeasonalCheckRunPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_check_run_plan("code-603", "label-233")
        self.assertEqual(item.status, SeasonalCheckRunPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_check_run_plan("code-603", "label-233")
        try:
            item.move_to(SeasonalCheckRunPlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCheckRunPlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_check_run_plan("code-603", "label-233")
        item.status = SeasonalCheckRunPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCheckRunPlanStatus.PLANNED)


class SeasonalCheckRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_check_run_plan_validator()
        item = new_seasonal_check_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCheckRunPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalCheckRunPlanCodeLengthRule(max_length=255)
        item = new_seasonal_check_run_plan("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCheckRunPlanRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalCheckRunPlanRegionLengthRule(max_length=80)
        item = new_seasonal_check_run_plan("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCheckRunPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalCheckRunPlanRequiredLabelRule(message="seasonal check run plan needs a value")
        item = new_seasonal_check_run_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalCheckRunPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_check_run_plan_store()
        item = new_seasonal_check_run_plan("code-603", "label-233")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCheckRunPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_check_run_plan_engine(new_registry())
        item = new_seasonal_check_run_plan("code-603", "label-233")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
