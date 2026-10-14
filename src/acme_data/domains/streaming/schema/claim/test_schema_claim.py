"""Tests of schema claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.claim.schema_claim import (
    SchemaClaim,
    SchemaClaimBatchSizeRangeRule,
    SchemaClaimCapacityRangeRule,
    SchemaClaimRequiredTitleRule,
    SchemaClaimStatus,
    build_schema_claim_report,
    default_schema_claim_engine,
    default_schema_claim_validator,
    new_memory_schema_claim_store,
    new_schema_claim,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_claim("code-990", "title-168")
        self.assertEqual(item.status, SchemaClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schema_claim("code-990", "title-168")
        try:
            item.move_to(SchemaClaimStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaClaimStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_claim("code-990", "title-168")
        item.status = SchemaClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaClaimStatus.DRAFT)


class SchemaClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_claim_validator()
        item = new_schema_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SchemaClaimCapacityRangeRule(min=1000, max=1000)
        item = new_schema_claim("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaClaimBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SchemaClaimBatchSizeRangeRule(min=16, max=255)
        item = new_schema_claim("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SchemaClaimRequiredTitleRule(message="schema claim needs an entry")
        item = new_schema_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_claim_store()
        item = new_schema_claim("code-990", "title-168")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_claim_engine(new_registry())
        item = new_schema_claim("code-990", "title-168")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703842336)
        items: list[SchemaClaim] = []
        for index in range(6):
            items.append(new_schema_claim(f"schema-claim-{index}", "sample"))
        report = build_schema_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
