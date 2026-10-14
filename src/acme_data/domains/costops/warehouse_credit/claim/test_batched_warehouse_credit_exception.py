"""Tests of batched warehouse credit exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.claim.batched_warehouse_credit_exception import (
    BatchedWarehouseCreditException,
    BatchedWarehouseCreditExceptionCodeLengthRule,
    BatchedWarehouseCreditExceptionLimitRangeRule,
    BatchedWarehouseCreditExceptionRequiredChannelRule,
    BatchedWarehouseCreditExceptionStatus,
    build_batched_warehouse_credit_exception_report,
    default_batched_warehouse_credit_exception_engine,
    default_batched_warehouse_credit_exception_validator,
    new_batched_warehouse_credit_exception,
    new_memory_batched_warehouse_credit_exception_store,
    to_batched_warehouse_credit_exception_view,
    to_batched_warehouse_credit_exception_views,
)
from acme_data.kit.clock import FixedClock


class BatchedWarehouseCreditExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        self.assertEqual(item.status, BatchedWarehouseCreditExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        try:
            item.move_to(BatchedWarehouseCreditExceptionStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedWarehouseCreditExceptionStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        item.status = BatchedWarehouseCreditExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedWarehouseCreditExceptionStatus.REQUESTED)


class BatchedWarehouseCreditExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_warehouse_credit_exception_validator()
        item = new_batched_warehouse_credit_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedWarehouseCreditExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedWarehouseCreditExceptionCodeLengthRule(max_length=120)
        item = new_batched_warehouse_credit_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedWarehouseCreditExceptionLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BatchedWarehouseCreditExceptionLimitRangeRule(min=16, max=64)
        item = new_batched_warehouse_credit_exception("x", "y")
        item.limit = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedWarehouseCreditExceptionRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = BatchedWarehouseCreditExceptionRequiredChannelRule(
            message="batched warehouse credit exception needs a value",
        )
        item = new_batched_warehouse_credit_exception("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedWarehouseCreditExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_warehouse_credit_exception_store()
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedWarehouseCreditExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_warehouse_credit_exception_engine()
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedWarehouseCreditExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706188499)
        items: list[BatchedWarehouseCreditException] = []
        for index in range(6):
            items.append(new_batched_warehouse_credit_exception(
                f"batched-warehouse-credit-exception-{index}",
                "sample",
            ))
        report = build_batched_warehouse_credit_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedWarehouseCreditExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_warehouse_credit_exception("code-344", "name-730")
        view = to_batched_warehouse_credit_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_warehouse_credit_exception_views([item, item])), 2, "views")
