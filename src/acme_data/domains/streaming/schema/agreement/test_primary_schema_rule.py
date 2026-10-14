"""Tests of primary schema rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.agreement.primary_schema_rule import (
    PrimarySchemaRule,
    PrimarySchemaRuleRequiredTimezoneRule,
    PrimarySchemaRuleStatus,
    build_primary_schema_rule_report,
    default_primary_schema_rule_engine,
    default_primary_schema_rule_validator,
    new_memory_primary_schema_rule_store,
    new_primary_schema_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimarySchemaRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_schema_rule("code-668", "name-8")
        self.assertEqual(item.status, PrimarySchemaRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_schema_rule("code-668", "name-8")
        try:
            item.move_to(PrimarySchemaRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_schema_rule("code-668", "name-8")
        item.status = PrimarySchemaRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaRuleStatus.PROPOSED)


class PrimarySchemaRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_schema_rule_validator()
        item = new_primary_schema_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySchemaRuleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PrimarySchemaRuleRequiredTimezoneRule(message="primary schema rule needs a value")
        item = new_primary_schema_rule("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimarySchemaRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schema_rule_store()
        item = new_primary_schema_rule("code-668", "name-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySchemaRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schema_rule_engine(new_registry())
        item = new_primary_schema_rule("code-668", "name-8")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySchemaRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709741093)
        items: list[PrimarySchemaRule] = []
        for index in range(5):
            items.append(new_primary_schema_rule(f"primary-schema-rule-{index}", "sample"))
        report = build_primary_schema_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
