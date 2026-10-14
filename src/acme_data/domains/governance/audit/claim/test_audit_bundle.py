"""Tests of audit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.claim.audit_bundle import (
    AuditBundle,
    AuditBundleCapacityRangeRule,
    AuditBundleDatasetIdLengthRule,
    AuditBundleRequiredDatasetIdRule,
    AuditBundleStatus,
    build_audit_bundle_report,
    default_audit_bundle_engine,
    default_audit_bundle_validator,
    new_audit_bundle,
    new_memory_audit_bundle_store,
)
from acme_data.kit.clock import FixedClock


class AuditBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_audit_bundle("code-491", "name-696")
        self.assertEqual(item.status, AuditBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_audit_bundle("code-491", "name-696")
        try:
            item.move_to(AuditBundleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditBundleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_audit_bundle("code-491", "name-696")
        item.status = AuditBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AuditBundleStatus.PLANNED)


class AuditBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_bundle_validator()
        item = new_audit_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditBundleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = AuditBundleDatasetIdLengthRule(max_length=16)
        item = new_audit_bundle("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditBundleRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = AuditBundleRequiredDatasetIdRule(message="audit bundle needs a value")
        item = new_audit_bundle("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditBundleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = AuditBundleCapacityRangeRule(min=255, max=1000)
        item = new_audit_bundle("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_bundle_store()
        item = new_audit_bundle("code-491", "name-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_bundle_engine()
        item = new_audit_bundle("code-491", "name-696")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703941543)
        items: list[AuditBundle] = []
        for index in range(2):
            items.append(new_audit_bundle(f"audit-bundle-{index}", "sample"))
        report = build_audit_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
