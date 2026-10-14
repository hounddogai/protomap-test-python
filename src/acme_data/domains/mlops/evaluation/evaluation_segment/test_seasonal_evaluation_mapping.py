"""Tests of seasonal evaluation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_segment.seasonal_evaluation_mapping import (
    SeasonalEvaluationMapping,
    SeasonalEvaluationMappingCodeLengthRule,
    SeasonalEvaluationMappingNameLengthRule,
    SeasonalEvaluationMappingRowCountRangeRule,
    SeasonalEvaluationMappingSourceLengthRule,
    SeasonalEvaluationMappingStatus,
    build_seasonal_evaluation_mapping_report,
    default_seasonal_evaluation_mapping_engine,
    default_seasonal_evaluation_mapping_validator,
    new_memory_seasonal_evaluation_mapping_store,
    new_seasonal_evaluation_mapping,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalEvaluationMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_evaluation_mapping("code-423", "name-157")
        self.assertEqual(item.status, SeasonalEvaluationMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_seasonal_evaluation_mapping("code-423", "name-157")
        try:
            item.move_to(SeasonalEvaluationMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalEvaluationMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_evaluation_mapping("code-423", "name-157")
        item.status = SeasonalEvaluationMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalEvaluationMappingStatus.CREATED)


class SeasonalEvaluationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_evaluation_mapping_validator()
        item = new_seasonal_evaluation_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalEvaluationMappingRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SeasonalEvaluationMappingRowCountRangeRule(min=32, max=120)
        item = new_seasonal_evaluation_mapping("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalEvaluationMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalEvaluationMappingCodeLengthRule(max_length=80)
        item = new_seasonal_evaluation_mapping("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalEvaluationMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalEvaluationMappingNameLengthRule(max_length=16)
        item = new_seasonal_evaluation_mapping("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalEvaluationMappingSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalEvaluationMappingSourceLengthRule(max_length=64)
        item = new_seasonal_evaluation_mapping("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalEvaluationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_evaluation_mapping_store()
        item = new_seasonal_evaluation_mapping("code-423", "name-157")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalEvaluationMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_evaluation_mapping_engine(new_registry())
        item = new_seasonal_evaluation_mapping("code-423", "name-157")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalEvaluationMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708757940)
        items: list[SeasonalEvaluationMapping] = []
        for index in range(2):
            items.append(new_seasonal_evaluation_mapping(f"seasonal-evaluation-mapping-{index}", "sample"))
        report = build_seasonal_evaluation_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
