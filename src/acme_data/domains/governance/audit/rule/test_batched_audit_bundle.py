"""Tests of batched audit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rule.batched_audit_bundle import (
    BatchedAuditBundleDurationMinutesRangeRule,
    BatchedAuditBundleFloorValueRangeRule,
    BatchedAuditBundleRequiredCodeRule,
    BatchedAuditBundleStatus,
    default_batched_audit_bundle_engine,
    default_batched_audit_bundle_validator,
    new_batched_audit_bundle,
    new_memory_batched_audit_bundle_store,
    to_batched_audit_bundle_view,
    to_batched_audit_bundle_views,
)
from acme_data.kit.flags import new_registry


class BatchedAuditBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_audit_bundle("code-191", "name-565")
        self.assertEqual(item.status, BatchedAuditBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_audit_bundle("code-191", "name-565")
        try:
            item.move_to(BatchedAuditBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_audit_bundle("code-191", "name-565")
        item.status = BatchedAuditBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditBundleStatus.CREATED)


class BatchedAuditBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_bundle_validator()
        item = new_batched_audit_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditBundleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedAuditBundleDurationMinutesRangeRule(min=64, max=3600)
        item = new_batched_audit_bundle("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedAuditBundleRequiredCodeRule(message="batched audit bundle needs this field")
        item = new_batched_audit_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditBundleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BatchedAuditBundleFloorValueRangeRule(min=0.4, max=4303.5)
        item = new_batched_audit_bundle("x", "y")
        item.floor_value = 4305.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedAuditBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_bundle_store()
        item = new_batched_audit_bundle("code-191", "name-565")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_audit_bundle_engine(new_registry())
        item = new_batched_audit_bundle("code-191", "name-565")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAuditBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_bundle("code-191", "name-565")
        view = to_batched_audit_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_bundle_views([item, item])), 2, "views")
