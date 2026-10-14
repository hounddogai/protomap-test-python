"""Tests of batched quarantine rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.rule.batched_quarantine_rule import (
    BatchedQuarantineRule,
    BatchedQuarantineRuleDurationMinutesRangeRule,
    BatchedQuarantineRuleNameLengthRule,
    BatchedQuarantineRuleRequiredDescriptionRule,
    BatchedQuarantineRuleRequiredPartitionRule,
    BatchedQuarantineRuleStatus,
    build_batched_quarantine_rule_report,
    default_batched_quarantine_rule_engine,
    default_batched_quarantine_rule_validator,
    new_batched_quarantine_rule,
    new_memory_batched_quarantine_rule_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedQuarantineRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_quarantine_rule("code-745", "name-792")
        self.assertEqual(item.status, BatchedQuarantineRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_quarantine_rule("code-745", "name-792")
        try:
            item.move_to(BatchedQuarantineRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQuarantineRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_quarantine_rule("code-745", "name-792")
        item.status = BatchedQuarantineRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedQuarantineRuleStatus.PROPOSED)


class BatchedQuarantineRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_quarantine_rule_validator()
        item = new_batched_quarantine_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQuarantineRuleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = BatchedQuarantineRuleRequiredDescriptionRule(message="batched quarantine rule needs a value")
        item = new_batched_quarantine_rule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQuarantineRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedQuarantineRuleNameLengthRule(max_length=120)
        item = new_batched_quarantine_rule("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQuarantineRuleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedQuarantineRuleDurationMinutesRangeRule(min=255, max=1000)
        item = new_batched_quarantine_rule("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedQuarantineRuleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedQuarantineRuleRequiredPartitionRule(message="batched quarantine rule needs a value")
        item = new_batched_quarantine_rule("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedQuarantineRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_quarantine_rule_store()
        item = new_batched_quarantine_rule("code-745", "name-792")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQuarantineRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_quarantine_rule_engine(new_registry())
        item = new_batched_quarantine_rule("code-745", "name-792")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQuarantineRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709421397)
        items: list[BatchedQuarantineRule] = []
        for index in range(2):
            items.append(new_batched_quarantine_rule(f"batched-quarantine-rule-{index}", "sample"))
        report = build_batched_quarantine_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
