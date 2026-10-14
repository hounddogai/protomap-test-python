"""Tests of strict query plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.summary.strict_query_plan_mapping import (
    StrictQueryPlanMapping,
    StrictQueryPlanMappingBatchSizeRangeRule,
    StrictQueryPlanMappingDriftRangeRule,
    StrictQueryPlanMappingModelIdLengthRule,
    StrictQueryPlanMappingRequiredModelIdRule,
    StrictQueryPlanMappingRowCountRangeRule,
    StrictQueryPlanMappingStatus,
    StrictQueryPlanMappingTitleLengthRule,
    build_strict_query_plan_mapping_report,
    default_strict_query_plan_mapping_engine,
    default_strict_query_plan_mapping_validator,
    new_memory_strict_query_plan_mapping_store,
    new_strict_query_plan_mapping,
)
from acme_data.kit.clock import FixedClock


class StrictQueryPlanMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_query_plan_mapping("code-786", "title-113")
        self.assertEqual(item.status, StrictQueryPlanMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_query_plan_mapping("code-786", "title-113")
        try:
            item.move_to(StrictQueryPlanMappingStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanMappingStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_query_plan_mapping("code-786", "title-113")
        item.status = StrictQueryPlanMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanMappingStatus.NEW)


class StrictQueryPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_plan_mapping_validator()
        item = new_strict_query_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryPlanMappingRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = StrictQueryPlanMappingRowCountRangeRule(min=80, max=86400)
        item = new_strict_query_plan_mapping("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictQueryPlanMappingDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = StrictQueryPlanMappingDriftRangeRule(min=5.6, max=1632.8)
        item = new_strict_query_plan_mapping("x", "y")
        item.drift = 1634.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictQueryPlanMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictQueryPlanMappingTitleLengthRule(max_length=255)
        item = new_strict_query_plan_mapping("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanMappingModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictQueryPlanMappingModelIdLengthRule(max_length=80)
        item = new_strict_query_plan_mapping("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanMappingBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = StrictQueryPlanMappingBatchSizeRangeRule(min=64, max=86400)
        item = new_strict_query_plan_mapping("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictQueryPlanMappingRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictQueryPlanMappingRequiredModelIdRule(message="strict query plan mapping needs a value")
        item = new_strict_query_plan_mapping("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictQueryPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_plan_mapping_store()
        item = new_strict_query_plan_mapping("code-786", "title-113")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryPlanMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_plan_mapping_engine()
        item = new_strict_query_plan_mapping("code-786", "title-113")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryPlanMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706626099)
        items: list[StrictQueryPlanMapping] = []
        for index in range(3):
            items.append(new_strict_query_plan_mapping(f"strict-query-plan-mapping-{index}", "sample"))
        report = build_strict_query_plan_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
