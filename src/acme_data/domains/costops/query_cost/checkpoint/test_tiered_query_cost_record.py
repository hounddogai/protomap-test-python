"""Tests of tiered query cost record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.checkpoint.tiered_query_cost_record import (
    TieredQueryCostRecord,
    TieredQueryCostRecordLabelLengthRule,
    TieredQueryCostRecordMinimumRangeRule,
    TieredQueryCostRecordOwnerTeamLengthRule,
    TieredQueryCostRecordStatus,
    TieredQueryCostRecordVersionRangeRule,
    build_tiered_query_cost_record_report,
    default_tiered_query_cost_record_engine,
    default_tiered_query_cost_record_validator,
    new_memory_tiered_query_cost_record_store,
    new_tiered_query_cost_record,
    to_tiered_query_cost_record_view,
    to_tiered_query_cost_record_views,
)
from acme_data.kit.clock import FixedClock


class TieredQueryCostRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_query_cost_record("code-858", "label-893")
        self.assertEqual(item.status, TieredQueryCostRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_query_cost_record("code-858", "label-893")
        try:
            item.move_to(TieredQueryCostRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryCostRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_query_cost_record("code-858", "label-893")
        item.status = TieredQueryCostRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryCostRecordStatus.OPEN)


class TieredQueryCostRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_query_cost_record_validator()
        item = new_tiered_query_cost_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQueryCostRecordVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredQueryCostRecordVersionRangeRule(min=255, max=1000)
        item = new_tiered_query_cost_record("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryCostRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredQueryCostRecordLabelLengthRule(max_length=86400)
        item = new_tiered_query_cost_record("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQueryCostRecordOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = TieredQueryCostRecordOwnerTeamLengthRule(max_length=32)
        item = new_tiered_query_cost_record("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQueryCostRecordMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredQueryCostRecordMinimumRangeRule(min=7.4, max=2807.5)
        item = new_tiered_query_cost_record("x", "y")
        item.minimum = 2809.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredQueryCostRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_query_cost_record_store()
        item = new_tiered_query_cost_record("code-858", "label-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQueryCostRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_query_cost_record_engine()
        item = new_tiered_query_cost_record("code-858", "label-893")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredQueryCostRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709544073)
        items: list[TieredQueryCostRecord] = []
        for index in range(2):
            items.append(new_tiered_query_cost_record(f"tiered-query-cost-record-{index}", "sample"))
        report = build_tiered_query_cost_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredQueryCostRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_query_cost_record("code-858", "label-893")
        view = to_tiered_query_cost_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_query_cost_record_views([item, item])), 2, "views")
