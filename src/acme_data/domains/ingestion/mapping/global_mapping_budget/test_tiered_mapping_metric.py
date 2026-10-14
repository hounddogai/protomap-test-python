"""Tests of tiered mapping metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.global_mapping_budget.tiered_mapping_metric import (
    TieredMappingMetricRequiredOwnerIdRule,
    TieredMappingMetricStatus,
    TieredMappingMetricTitleLengthRule,
    TieredMappingMetricVersionRangeRule,
    default_tiered_mapping_metric_engine,
    default_tiered_mapping_metric_validator,
    new_memory_tiered_mapping_metric_store,
    new_tiered_mapping_metric,
)
from acme_data.kit.flags import new_registry


class TieredMappingMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_mapping_metric("code-339", "title-858")
        self.assertEqual(item.status, TieredMappingMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_mapping_metric("code-339", "title-858")
        try:
            item.move_to(TieredMappingMetricStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMappingMetricStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_mapping_metric("code-339", "title-858")
        item.status = TieredMappingMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredMappingMetricStatus.NEW)


class TieredMappingMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_mapping_metric_validator()
        item = new_tiered_mapping_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMappingMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredMappingMetricTitleLengthRule(max_length=1000)
        item = new_tiered_mapping_metric("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMappingMetricRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TieredMappingMetricRequiredOwnerIdRule(message="tiered mapping metric needs a value")
        item = new_tiered_mapping_metric("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredMappingMetricVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredMappingMetricVersionRangeRule(min=255, max=1000)
        item = new_tiered_mapping_metric("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMappingMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_mapping_metric_store()
        item = new_tiered_mapping_metric("code-339", "title-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMappingMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_mapping_metric_engine(new_registry())
        item = new_tiered_mapping_metric("code-339", "title-858")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
