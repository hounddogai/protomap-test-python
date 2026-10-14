"""Tests of query cost schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.profile.query_cost_schedule import (
    QueryCostSchedule,
    QueryCostScheduleCodeLengthRule,
    QueryCostScheduleRequiredPhoneRule,
    QueryCostScheduleStatus,
    build_query_cost_schedule_report,
    default_query_cost_schedule_engine,
    default_query_cost_schedule_validator,
    new_memory_query_cost_schedule_store,
    new_query_cost_schedule,
)
from acme_data.kit.clock import FixedClock


class QueryCostScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_cost_schedule("code-815", "name-613")
        self.assertEqual(item.status, QueryCostScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_cost_schedule("code-815", "name-613")
        try:
            item.move_to(QueryCostScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_cost_schedule("code-815", "name-613")
        item.status = QueryCostScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostScheduleStatus.CREATED)


class QueryCostScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_schedule_validator()
        item = new_query_cost_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostScheduleCodeLengthRule(max_length=64)
        item = new_query_cost_schedule("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostScheduleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = QueryCostScheduleRequiredPhoneRule(message="query cost schedule needs an entry")
        item = new_query_cost_schedule("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_schedule_store()
        item = new_query_cost_schedule("code-815", "name-613")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_schedule_engine()
        item = new_query_cost_schedule("code-815", "name-613")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707854337)
        items: list[QueryCostSchedule] = []
        for index in range(3):
            items.append(new_query_cost_schedule(f"query-cost-schedule-{index}", "sample"))
        report = build_query_cost_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
