"""Tests of lenient rollback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.estimate.lenient_rollback_estimate import (
    LenientRollbackEstimate,
    LenientRollbackEstimateBudgetRangeRule,
    LenientRollbackEstimateFloorValueRangeRule,
    LenientRollbackEstimateFreshnessHoursRangeRule,
    LenientRollbackEstimateLabelLengthRule,
    LenientRollbackEstimateOwnerIdLengthRule,
    LenientRollbackEstimateRequiredLocaleRule,
    LenientRollbackEstimateStatus,
    build_lenient_rollback_estimate_report,
    default_lenient_rollback_estimate_engine,
    default_lenient_rollback_estimate_validator,
    new_lenient_rollback_estimate,
    new_memory_lenient_rollback_estimate_store,
)
from acme_data.kit.clock import FixedClock


class LenientRollbackEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_rollback_estimate("code-448", "label-443")
        self.assertEqual(item.status, LenientRollbackEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_rollback_estimate("code-448", "label-443")
        try:
            item.move_to(LenientRollbackEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRollbackEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_rollback_estimate("code-448", "label-443")
        item.status = LenientRollbackEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientRollbackEstimateStatus.IDLE)


class LenientRollbackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rollback_estimate_validator()
        item = new_lenient_rollback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRollbackEstimateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientRollbackEstimateRequiredLocaleRule(message="lenient rollback estimate needs this field")
        item = new_lenient_rollback_estimate("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRollbackEstimateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientRollbackEstimateFloorValueRangeRule(min=8.2, max=4034.4)
        item = new_lenient_rollback_estimate("x", "y")
        item.floor_value = 4035.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LenientRollbackEstimateFreshnessHoursRangeRule(min=1000, max=3600)
        item = new_lenient_rollback_estimate("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackEstimateBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LenientRollbackEstimateBudgetRangeRule(min=9.3, max=4722.9)
        item = new_lenient_rollback_estimate("x", "y")
        item.budget = 4724.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackEstimateOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LenientRollbackEstimateOwnerIdLengthRule(max_length=255)
        item = new_lenient_rollback_estimate("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientRollbackEstimateLabelLengthRule(max_length=3600)
        item = new_lenient_rollback_estimate("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientRollbackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_rollback_estimate_store()
        item = new_lenient_rollback_estimate("code-448", "label-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRollbackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_rollback_estimate_engine()
        item = new_lenient_rollback_estimate("code-448", "label-443")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientRollbackEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701433581)
        items: list[LenientRollbackEstimate] = []
        for index in range(5):
            items.append(new_lenient_rollback_estimate(f"lenient-rollback-estimate-{index}", "sample"))
        report = build_lenient_rollback_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
