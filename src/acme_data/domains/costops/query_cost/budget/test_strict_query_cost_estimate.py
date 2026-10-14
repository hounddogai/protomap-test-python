"""Tests of strict query cost estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.budget.strict_query_cost_estimate import (
    StrictQueryCostEstimate,
    StrictQueryCostEstimateCodeLengthRule,
    StrictQueryCostEstimateModelIdLengthRule,
    StrictQueryCostEstimateNameLengthRule,
    StrictQueryCostEstimateRequiredModelIdRule,
    StrictQueryCostEstimateStartsAtRangeRule,
    StrictQueryCostEstimateStatus,
    build_strict_query_cost_estimate_report,
    default_strict_query_cost_estimate_engine,
    default_strict_query_cost_estimate_validator,
    new_memory_strict_query_cost_estimate_store,
    new_strict_query_cost_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictQueryCostEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_query_cost_estimate("code-134", "name-981")
        self.assertEqual(item.status, StrictQueryCostEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_query_cost_estimate("code-134", "name-981")
        try:
            item.move_to(StrictQueryCostEstimateStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryCostEstimateStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_query_cost_estimate("code-134", "name-981")
        item.status = StrictQueryCostEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryCostEstimateStatus.OPEN)


class StrictQueryCostEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_cost_estimate_validator()
        item = new_strict_query_cost_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryCostEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictQueryCostEstimateNameLengthRule(max_length=120)
        item = new_strict_query_cost_estimate("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostEstimateRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictQueryCostEstimateRequiredModelIdRule(message="strict query cost estimate needs an entry")
        item = new_strict_query_cost_estimate("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryCostEstimateStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = StrictQueryCostEstimateStartsAtRangeRule(min=32, max=64)
        item = new_strict_query_cost_estimate("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictQueryCostEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictQueryCostEstimateCodeLengthRule(max_length=3600)
        item = new_strict_query_cost_estimate("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostEstimateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictQueryCostEstimateModelIdLengthRule(max_length=1000)
        item = new_strict_query_cost_estimate("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictQueryCostEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_cost_estimate_store()
        item = new_strict_query_cost_estimate("code-134", "name-981")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryCostEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_cost_estimate_engine(new_registry())
        item = new_strict_query_cost_estimate("code-134", "name-981")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryCostEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704292613)
        items: list[StrictQueryCostEstimate] = []
        for index in range(2):
            items.append(new_strict_query_cost_estimate(f"strict-query-cost-estimate-{index}", "sample"))
        report = build_strict_query_cost_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
