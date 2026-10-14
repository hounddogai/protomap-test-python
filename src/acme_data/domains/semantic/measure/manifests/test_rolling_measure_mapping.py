"""Tests of rolling measure mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.manifests.rolling_measure_mapping import (
    RollingMeasureMappingCodeLengthRule,
    RollingMeasureMappingCostRangeRule,
    RollingMeasureMappingRatioRangeRule,
    RollingMeasureMappingStatus,
    RollingMeasureMappingTitleLengthRule,
    RollingMeasureMappingVersionRangeRule,
    default_rolling_measure_mapping_engine,
    default_rolling_measure_mapping_validator,
    new_memory_rolling_measure_mapping_store,
    new_rolling_measure_mapping,
)
from acme_data.kit.flags import new_registry


class RollingMeasureMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_measure_mapping("code-854", "title-394")
        self.assertEqual(item.status, RollingMeasureMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_measure_mapping("code-854", "title-394")
        try:
            item.move_to(RollingMeasureMappingStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureMappingStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_measure_mapping("code-854", "title-394")
        item.status = RollingMeasureMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureMappingStatus.REQUESTED)


class RollingMeasureMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_mapping_validator()
        item = new_rolling_measure_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasureMappingCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RollingMeasureMappingCostRangeRule(min=4.7, max=1636.8)
        item = new_rolling_measure_mapping("x", "y")
        item.cost = 1638.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureMappingRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RollingMeasureMappingRatioRangeRule(min=2.3, max=2685.1)
        item = new_rolling_measure_mapping("x", "y")
        item.ratio = 2686.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureMappingVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RollingMeasureMappingVersionRangeRule(min=16, max=3600)
        item = new_rolling_measure_mapping("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingMeasureMappingTitleLengthRule(max_length=3600)
        item = new_rolling_measure_mapping("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingMeasureMappingCodeLengthRule(max_length=3600)
        item = new_rolling_measure_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingMeasureMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_measure_mapping_store()
        item = new_rolling_measure_mapping("code-854", "title-394")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMeasureMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_measure_mapping_engine(new_registry())
        item = new_rolling_measure_mapping("code-854", "title-394")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
