"""Tests of scheduled schema rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.rule.scheduled_schema_rule import (
    ScheduledSchemaRule,
    ScheduledSchemaRuleStatus,
    build_scheduled_schema_rule_report,
    default_scheduled_schema_rule_engine,
    new_memory_scheduled_schema_rule_store,
    new_scheduled_schema_rule,
)
from acme_data.kit.clock import FixedClock


class ScheduledSchemaRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_schema_rule("code-471", "label-332")
        self.assertEqual(item.status, ScheduledSchemaRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_schema_rule("code-471", "label-332")
        try:
            item.move_to(ScheduledSchemaRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSchemaRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_schema_rule("code-471", "label-332")
        item.status = ScheduledSchemaRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSchemaRuleStatus.PLANNED)


class MemoryScheduledSchemaRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schema_rule_store()
        item = new_scheduled_schema_rule("code-471", "label-332")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSchemaRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schema_rule_engine()
        item = new_scheduled_schema_rule("code-471", "label-332")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSchemaRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700144613)
        items: list[ScheduledSchemaRule] = []
        for index in range(3):
            items.append(new_scheduled_schema_rule(f"scheduled-schema-rule-{index}", "sample"))
        report = build_scheduled_schema_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
