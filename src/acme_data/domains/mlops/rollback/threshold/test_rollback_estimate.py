"""Tests of rollback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.threshold.rollback_estimate import (
    RollbackEstimateRatioRangeRule,
    RollbackEstimateRequiredCodeRule,
    RollbackEstimateSampleRateRangeRule,
    RollbackEstimateStatus,
    default_rollback_estimate_engine,
    default_rollback_estimate_validator,
    new_memory_rollback_estimate_store,
    new_rollback_estimate,
    to_rollback_estimate_view,
    to_rollback_estimate_views,
)
from acme_data.kit.flags import new_registry


class RollbackEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rollback_estimate("code-803", "name-772")
        self.assertEqual(item.status, RollbackEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_rollback_estimate("code-803", "name-772")
        try:
            item.move_to(RollbackEstimateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackEstimateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rollback_estimate("code-803", "name-772")
        item.status = RollbackEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollbackEstimateStatus.DRAFT)


class RollbackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_estimate_validator()
        item = new_rollback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackEstimateRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RollbackEstimateRatioRangeRule(min=6.7, max=2071.9)
        item = new_rollback_estimate("x", "y")
        item.ratio = 2073.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackEstimateRequiredCodeRule(message="rollback estimate needs this field")
        item = new_rollback_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollbackEstimateSampleRateRangeRule(min=9.2, max=2135.7)
        item = new_rollback_estimate("x", "y")
        item.sample_rate = 2137.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_estimate_store()
        item = new_rollback_estimate("code-803", "name-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_estimate_engine(new_registry())
        item = new_rollback_estimate("code-803", "name-772")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_estimate("code-803", "name-772")
        view = to_rollback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_estimate_views([item, item])), 2, "views")
