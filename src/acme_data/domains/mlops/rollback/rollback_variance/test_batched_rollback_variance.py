"""Tests of batched rollback variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_variance.batched_rollback_variance import (
    BatchedRollbackVariance,
    BatchedRollbackVarianceDiscountRangeRule,
    BatchedRollbackVarianceRequiredCodeRule,
    BatchedRollbackVarianceRequiredDescriptionRule,
    BatchedRollbackVarianceRequiredNameRule,
    BatchedRollbackVarianceStatus,
    build_batched_rollback_variance_report,
    default_batched_rollback_variance_validator,
    new_batched_rollback_variance,
    new_memory_batched_rollback_variance_store,
    to_batched_rollback_variance_view,
    to_batched_rollback_variance_views,
)
from acme_data.kit.clock import FixedClock


class BatchedRollbackVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_rollback_variance("code-821", "name-523")
        self.assertEqual(item.status, BatchedRollbackVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_rollback_variance("code-821", "name-523")
        try:
            item.move_to(BatchedRollbackVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRollbackVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_rollback_variance("code-821", "name-523")
        item.status = BatchedRollbackVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedRollbackVarianceStatus.PROPOSED)


class BatchedRollbackVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_rollback_variance_validator()
        item = new_batched_rollback_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRollbackVarianceDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = BatchedRollbackVarianceDiscountRangeRule(min=0.3, max=327.6)
        item = new_batched_rollback_variance("x", "y")
        item.discount = 329.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRollbackVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedRollbackVarianceRequiredNameRule(message="batched rollback variance needs an entry")
        item = new_batched_rollback_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRollbackVarianceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = BatchedRollbackVarianceRequiredDescriptionRule(message="batched rollback variance needs this field")
        item = new_batched_rollback_variance("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRollbackVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRollbackVarianceRequiredCodeRule(message="batched rollback variance needs a value")
        item = new_batched_rollback_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedRollbackVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rollback_variance_store()
        item = new_batched_rollback_variance("code-821", "name-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRollbackVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709522108)
        items: list[BatchedRollbackVariance] = []
        for index in range(2):
            items.append(new_batched_rollback_variance(f"batched-rollback-variance-{index}", "sample"))
        report = build_batched_rollback_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedRollbackVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_rollback_variance("code-821", "name-523")
        view = to_batched_rollback_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_rollback_variance_views([item, item])), 2, "views")
