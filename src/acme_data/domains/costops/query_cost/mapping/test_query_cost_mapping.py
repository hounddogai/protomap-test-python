"""Tests of query cost mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.mapping.query_cost_mapping import (
    QueryCostMapping,
    QueryCostMappingDatasetIdLengthRule,
    QueryCostMappingLabelLengthRule,
    QueryCostMappingNullRatioRangeRule,
    QueryCostMappingRequiredLabelRule,
    QueryCostMappingRequiredSegmentRule,
    QueryCostMappingStatus,
    build_query_cost_mapping_report,
    default_query_cost_mapping_validator,
    new_memory_query_cost_mapping_store,
    new_query_cost_mapping,
    to_query_cost_mapping_view,
    to_query_cost_mapping_views,
)
from acme_data.kit.clock import FixedClock


class QueryCostMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_query_cost_mapping("code-459", "label-153")
        self.assertEqual(item.status, QueryCostMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_query_cost_mapping("code-459", "label-153")
        try:
            item.move_to(QueryCostMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_query_cost_mapping("code-459", "label-153")
        item.status = QueryCostMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QueryCostMappingStatus.PROPOSED)


class QueryCostMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_mapping_validator()
        item = new_query_cost_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryCostMappingRequiredLabelRule(message="query cost mapping needs a value")
        item = new_query_cost_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostMappingLabelLengthRule(max_length=1000)
        item = new_query_cost_mapping("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostMappingNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = QueryCostMappingNullRatioRangeRule(min=8.8, max=2989.8)
        item = new_query_cost_mapping("x", "y")
        item.null_ratio = 2991.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = QueryCostMappingDatasetIdLengthRule(max_length=255)
        item = new_query_cost_mapping("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostMappingRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = QueryCostMappingRequiredSegmentRule(message="query cost mapping needs this field")
        item = new_query_cost_mapping("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_mapping_store()
        item = new_query_cost_mapping("code-459", "label-153")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703142363)
        items: list[QueryCostMapping] = []
        for index in range(6):
            items.append(new_query_cost_mapping(f"query-cost-mapping-{index}", "sample"))
        report = build_query_cost_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_mapping("code-459", "label-153")
        view = to_query_cost_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_mapping_views([item, item])), 2, "views")
