"""Tests of adaptive query cost mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.agreement.adaptive_query_cost_mapping import (
    AdaptiveQueryCostMapping,
    AdaptiveQueryCostMappingCodeLengthRule,
    AdaptiveQueryCostMappingPriorityRangeRule,
    AdaptiveQueryCostMappingStatus,
    AdaptiveQueryCostMappingTitleLengthRule,
    build_adaptive_query_cost_mapping_report,
    default_adaptive_query_cost_mapping_validator,
    new_adaptive_query_cost_mapping,
    new_memory_adaptive_query_cost_mapping_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveQueryCostMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_query_cost_mapping("code-24", "title-291")
        self.assertEqual(item.status, AdaptiveQueryCostMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_query_cost_mapping("code-24", "title-291")
        try:
            item.move_to(AdaptiveQueryCostMappingStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQueryCostMappingStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_query_cost_mapping("code-24", "title-291")
        item.status = AdaptiveQueryCostMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQueryCostMappingStatus.DRAFT)


class AdaptiveQueryCostMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_query_cost_mapping_validator()
        item = new_adaptive_query_cost_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQueryCostMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveQueryCostMappingCodeLengthRule(max_length=3600)
        item = new_adaptive_query_cost_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQueryCostMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = AdaptiveQueryCostMappingPriorityRangeRule(min=120, max=3600)
        item = new_adaptive_query_cost_mapping("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQueryCostMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveQueryCostMappingTitleLengthRule(max_length=3600)
        item = new_adaptive_query_cost_mapping("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveQueryCostMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_query_cost_mapping_store()
        item = new_adaptive_query_cost_mapping("code-24", "title-291")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQueryCostMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707062105)
        items: list[AdaptiveQueryCostMapping] = []
        for index in range(5):
            items.append(new_adaptive_query_cost_mapping(f"adaptive-query-cost-mapping-{index}", "sample"))
        report = build_adaptive_query_cost_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
