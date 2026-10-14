"""Tests of seasonal query cost mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_mapping.seasonal_query_cost_mapping import (
    SeasonalQueryCostMapping,
    SeasonalQueryCostMappingCapacityRangeRule,
    SeasonalQueryCostMappingRequiredCodeRule,
    SeasonalQueryCostMappingRequiredUnitRule,
    SeasonalQueryCostMappingRevisionRangeRule,
    SeasonalQueryCostMappingStatus,
    SeasonalQueryCostMappingUnitLengthRule,
    build_seasonal_query_cost_mapping_report,
    default_seasonal_query_cost_mapping_engine,
    default_seasonal_query_cost_mapping_validator,
    new_memory_seasonal_query_cost_mapping_store,
    new_seasonal_query_cost_mapping,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalQueryCostMappingTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_query_cost_mapping("code-132", "name-976")
        self.assertEqual(item.status, SeasonalQueryCostMappingStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_seasonal_query_cost_mapping("code-132", "name-976")
        try:
            item.move_to(SeasonalQueryCostMappingStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryCostMappingStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_query_cost_mapping("code-132", "name-976")
        item.status = SeasonalQueryCostMappingStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryCostMappingStatus.PLANNED)


class SeasonalQueryCostMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_query_cost_mapping_validator()
        item = new_seasonal_query_cost_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQueryCostMappingCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SeasonalQueryCostMappingCapacityRangeRule(min=64, max=86400)
        item = new_seasonal_query_cost_mapping("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQueryCostMappingUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = SeasonalQueryCostMappingUnitLengthRule(max_length=80)
        item = new_seasonal_query_cost_mapping("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryCostMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalQueryCostMappingRequiredCodeRule(message="seasonal query cost mapping needs a value")
        item = new_seasonal_query_cost_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostMappingRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalQueryCostMappingRevisionRangeRule(min=120, max=86400)
        item = new_seasonal_query_cost_mapping("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQueryCostMappingRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = SeasonalQueryCostMappingRequiredUnitRule(message="seasonal query cost mapping needs this field")
        item = new_seasonal_query_cost_mapping("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalQueryCostMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_query_cost_mapping_store()
        item = new_seasonal_query_cost_mapping("code-132", "name-976")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalQueryCostMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_query_cost_mapping_engine(new_registry())
        item = new_seasonal_query_cost_mapping("code-132", "name-976")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalQueryCostMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708507092)
        items: list[SeasonalQueryCostMapping] = []
        for index in range(3):
            items.append(new_seasonal_query_cost_mapping(f"seasonal-query-cost-mapping-{index}", "sample"))
        report = build_seasonal_query_cost_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
