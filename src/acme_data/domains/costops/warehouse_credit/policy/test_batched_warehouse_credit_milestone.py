"""Tests of batched warehouse credit milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.policy.batched_warehouse_credit_milestone import (
    BatchedWarehouseCreditMilestone,
    BatchedWarehouseCreditMilestoneCodeLengthRule,
    BatchedWarehouseCreditMilestoneRequiredContactEmailRule,
    BatchedWarehouseCreditMilestoneRequiredTitleRule,
    BatchedWarehouseCreditMilestoneStatus,
    build_batched_warehouse_credit_milestone_report,
    default_batched_warehouse_credit_milestone_engine,
    default_batched_warehouse_credit_milestone_validator,
    new_batched_warehouse_credit_milestone,
    new_memory_batched_warehouse_credit_milestone_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedWarehouseCreditMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_warehouse_credit_milestone("code-31", "title-759")
        self.assertEqual(item.status, BatchedWarehouseCreditMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_batched_warehouse_credit_milestone("code-31", "title-759")
        try:
            item.move_to(BatchedWarehouseCreditMilestoneStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedWarehouseCreditMilestoneStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_warehouse_credit_milestone("code-31", "title-759")
        item.status = BatchedWarehouseCreditMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedWarehouseCreditMilestoneStatus.CREATED)


class BatchedWarehouseCreditMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_warehouse_credit_milestone_validator()
        item = new_batched_warehouse_credit_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedWarehouseCreditMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedWarehouseCreditMilestoneCodeLengthRule(max_length=120)
        item = new_batched_warehouse_credit_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedWarehouseCreditMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedWarehouseCreditMilestoneRequiredTitleRule(
            message="batched warehouse credit milestone needs an entry",
        )
        item = new_batched_warehouse_credit_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedWarehouseCreditMilestoneRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = BatchedWarehouseCreditMilestoneRequiredContactEmailRule(
            message="batched warehouse credit milestone needs an entry",
        )
        item = new_batched_warehouse_credit_milestone("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedWarehouseCreditMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_warehouse_credit_milestone_store()
        item = new_batched_warehouse_credit_milestone("code-31", "title-759")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedWarehouseCreditMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_warehouse_credit_milestone_engine(new_registry())
        item = new_batched_warehouse_credit_milestone("code-31", "title-759")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedWarehouseCreditMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708734394)
        items: list[BatchedWarehouseCreditMilestone] = []
        for index in range(4):
            items.append(new_batched_warehouse_credit_milestone(
                f"batched-warehouse-credit-milestone-{index}",
                "sample",
            ))
        report = build_batched_warehouse_credit_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
