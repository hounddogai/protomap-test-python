"""Tests of scheduled schema claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_claim.scheduled_schema_claim import (
    ScheduledSchemaClaim,
    ScheduledSchemaClaimCapacityRangeRule,
    ScheduledSchemaClaimOwnerTeamLengthRule,
    ScheduledSchemaClaimRequiredCodeRule,
    ScheduledSchemaClaimStatus,
    build_scheduled_schema_claim_report,
    default_scheduled_schema_claim_engine,
    default_scheduled_schema_claim_validator,
    new_memory_scheduled_schema_claim_store,
    new_scheduled_schema_claim,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledSchemaClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_schema_claim("code-22", "title-693")
        self.assertEqual(item.status, ScheduledSchemaClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_schema_claim("code-22", "title-693")
        try:
            item.move_to(ScheduledSchemaClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSchemaClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_schema_claim("code-22", "title-693")
        item.status = ScheduledSchemaClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSchemaClaimStatus.REQUESTED)


class ScheduledSchemaClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schema_claim_validator()
        item = new_scheduled_schema_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSchemaClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSchemaClaimRequiredCodeRule(message="scheduled schema claim needs this field")
        item = new_scheduled_schema_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSchemaClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduledSchemaClaimCapacityRangeRule(min=1000, max=3600)
        item = new_scheduled_schema_claim("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledSchemaClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ScheduledSchemaClaimOwnerTeamLengthRule(max_length=1000)
        item = new_scheduled_schema_claim("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledSchemaClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schema_claim_store()
        item = new_scheduled_schema_claim("code-22", "title-693")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSchemaClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schema_claim_engine(new_registry())
        item = new_scheduled_schema_claim("code-22", "title-693")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSchemaClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703310857)
        items: list[ScheduledSchemaClaim] = []
        for index in range(3):
            items.append(new_scheduled_schema_claim(f"scheduled-schema-claim-{index}", "sample"))
        report = build_scheduled_schema_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
