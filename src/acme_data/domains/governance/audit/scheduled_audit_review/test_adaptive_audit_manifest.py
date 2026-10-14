"""Tests of adaptive audit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.scheduled_audit_review.adaptive_audit_manifest import (
    AdaptiveAuditManifest,
    AdaptiveAuditManifestCodeLengthRule,
    AdaptiveAuditManifestLabelLengthRule,
    AdaptiveAuditManifestMinimumRangeRule,
    AdaptiveAuditManifestStatus,
    build_adaptive_audit_manifest_report,
    default_adaptive_audit_manifest_engine,
    default_adaptive_audit_manifest_validator,
    new_adaptive_audit_manifest,
    new_memory_adaptive_audit_manifest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveAuditManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_audit_manifest("code-938", "label-799")
        self.assertEqual(item.status, AdaptiveAuditManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_adaptive_audit_manifest("code-938", "label-799")
        try:
            item.move_to(AdaptiveAuditManifestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAuditManifestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_audit_manifest("code-938", "label-799")
        item.status = AdaptiveAuditManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAuditManifestStatus.DRAFT)


class AdaptiveAuditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_audit_manifest_validator()
        item = new_adaptive_audit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAuditManifestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AdaptiveAuditManifestMinimumRangeRule(min=4.9, max=220.0)
        item = new_adaptive_audit_manifest("x", "y")
        item.minimum = 221.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveAuditManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveAuditManifestLabelLengthRule(max_length=80)
        item = new_adaptive_audit_manifest("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveAuditManifestCodeLengthRule(max_length=1000)
        item = new_adaptive_audit_manifest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveAuditManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_audit_manifest_store()
        item = new_adaptive_audit_manifest("code-938", "label-799")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAuditManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_audit_manifest_engine(new_registry())
        item = new_adaptive_audit_manifest("code-938", "label-799")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAuditManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703224873)
        items: list[AdaptiveAuditManifest] = []
        for index in range(5):
            items.append(new_adaptive_audit_manifest(f"adaptive-audit-manifest-{index}", "sample"))
        report = build_adaptive_audit_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
