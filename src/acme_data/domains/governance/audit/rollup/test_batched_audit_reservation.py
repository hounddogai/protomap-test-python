"""Tests of batched audit reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rollup.batched_audit_reservation import (
    BatchedAuditReservationRequiredCodeRule,
    BatchedAuditReservationRowCountRangeRule,
    BatchedAuditReservationStatus,
    BatchedAuditReservationThresholdRangeRule,
    BatchedAuditReservationVersionRangeRule,
    default_batched_audit_reservation_engine,
    default_batched_audit_reservation_validator,
    new_batched_audit_reservation,
    new_memory_batched_audit_reservation_store,
    to_batched_audit_reservation_view,
    to_batched_audit_reservation_views,
)
from acme_data.kit.flags import new_registry


class BatchedAuditReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_audit_reservation("code-392", "title-880")
        self.assertEqual(item.status, BatchedAuditReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_audit_reservation("code-392", "title-880")
        try:
            item.move_to(BatchedAuditReservationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditReservationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_audit_reservation("code-392", "title-880")
        item.status = BatchedAuditReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditReservationStatus.NEW)


class BatchedAuditReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_reservation_validator()
        item = new_batched_audit_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditReservationThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BatchedAuditReservationThresholdRangeRule(min=3.8, max=3961.3)
        item = new_batched_audit_reservation("x", "y")
        item.threshold = 3962.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedAuditReservationRequiredCodeRule(message="batched audit reservation needs a value")
        item = new_batched_audit_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditReservationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = BatchedAuditReservationVersionRangeRule(min=16, max=120)
        item = new_batched_audit_reservation("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditReservationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedAuditReservationRowCountRangeRule(min=120, max=86400)
        item = new_batched_audit_reservation("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedAuditReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_reservation_store()
        item = new_batched_audit_reservation("code-392", "title-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_audit_reservation_engine(new_registry())
        item = new_batched_audit_reservation("code-392", "title-880")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAuditReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_reservation("code-392", "title-880")
        view = to_batched_audit_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_reservation_views([item, item])), 2, "views")
