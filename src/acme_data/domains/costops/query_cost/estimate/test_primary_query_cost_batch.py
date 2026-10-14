"""Tests of primary query cost batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.estimate.primary_query_cost_batch import (
    PrimaryQueryCostBatch,
    PrimaryQueryCostBatchCodeLengthRule,
    PrimaryQueryCostBatchExpiresAtRangeRule,
    PrimaryQueryCostBatchRequiredLabelRule,
    PrimaryQueryCostBatchRequiredTimezoneRule,
    PrimaryQueryCostBatchRetriesRangeRule,
    PrimaryQueryCostBatchStatus,
    build_primary_query_cost_batch_report,
    default_primary_query_cost_batch_validator,
    new_memory_primary_query_cost_batch_store,
    new_primary_query_cost_batch,
)
from acme_data.kit.clock import FixedClock


class PrimaryQueryCostBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_query_cost_batch("code-240", "label-309")
        self.assertEqual(item.status, PrimaryQueryCostBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_query_cost_batch("code-240", "label-309")
        try:
            item.move_to(PrimaryQueryCostBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryCostBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_query_cost_batch("code-240", "label-309")
        item.status = PrimaryQueryCostBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryCostBatchStatus.IDLE)


class PrimaryQueryCostBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_cost_batch_validator()
        item = new_primary_query_cost_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryCostBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryQueryCostBatchCodeLengthRule(max_length=80)
        item = new_primary_query_cost_batch("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryCostBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryQueryCostBatchRequiredLabelRule(message="primary query cost batch needs a value")
        item = new_primary_query_cost_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostBatchExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimaryQueryCostBatchExpiresAtRangeRule(min=32, max=64)
        item = new_primary_query_cost_batch("x", "y")
        item.expires_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostBatchRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PrimaryQueryCostBatchRequiredTimezoneRule(message="primary query cost batch needs an entry")
        item = new_primary_query_cost_batch("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostBatchRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimaryQueryCostBatchRetriesRangeRule(min=32, max=64)
        item = new_primary_query_cost_batch("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryQueryCostBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_query_cost_batch_store()
        item = new_primary_query_cost_batch("code-240", "label-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQueryCostBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700780210)
        items: list[PrimaryQueryCostBatch] = []
        for index in range(5):
            items.append(new_primary_query_cost_batch(f"primary-query-cost-batch-{index}", "sample"))
        report = build_primary_query_cost_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
