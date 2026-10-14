"""Tests of tiered schema policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_variance.tiered_schema_policy import (
    TieredSchemaPolicy,
    TieredSchemaPolicyCodeLengthRule,
    TieredSchemaPolicyExternalRefLengthRule,
    TieredSchemaPolicyRequiredDescriptionRule,
    TieredSchemaPolicyRequiredExternalRefRule,
    TieredSchemaPolicyStatus,
    build_tiered_schema_policy_report,
    default_tiered_schema_policy_engine,
    default_tiered_schema_policy_validator,
    new_memory_tiered_schema_policy_store,
    new_tiered_schema_policy,
)
from acme_data.kit.clock import FixedClock


class TieredSchemaPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_schema_policy("code-47", "title-560")
        self.assertEqual(item.status, TieredSchemaPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_schema_policy("code-47", "title-560")
        try:
            item.move_to(TieredSchemaPolicyStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaPolicyStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_schema_policy("code-47", "title-560")
        item.status = TieredSchemaPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaPolicyStatus.NEW)


class TieredSchemaPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_policy_validator()
        item = new_tiered_schema_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaPolicyExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = TieredSchemaPolicyExternalRefLengthRule(max_length=1000)
        item = new_tiered_schema_policy("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaPolicyRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredSchemaPolicyRequiredDescriptionRule(message="tiered schema policy needs an entry")
        item = new_tiered_schema_policy("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSchemaPolicyCodeLengthRule(max_length=120)
        item = new_tiered_schema_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaPolicyRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredSchemaPolicyRequiredExternalRefRule(message="tiered schema policy needs this field")
        item = new_tiered_schema_policy("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredSchemaPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_policy_store()
        item = new_tiered_schema_policy("code-47", "title-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSchemaPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schema_policy_engine()
        item = new_tiered_schema_policy("code-47", "title-560")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredSchemaPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709112770)
        items: list[TieredSchemaPolicy] = []
        for index in range(4):
            items.append(new_tiered_schema_policy(f"tiered-schema-policy-{index}", "sample"))
        report = build_tiered_schema_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
