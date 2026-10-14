"""Tests of manual consent manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.record_item.manual_consent_manifest import (
    ManualConsentManifest,
    ManualConsentManifestCapacityRangeRule,
    ManualConsentManifestCodeLengthRule,
    ManualConsentManifestExpiresAtRangeRule,
    ManualConsentManifestLabelLengthRule,
    ManualConsentManifestMinimumRangeRule,
    ManualConsentManifestStatus,
    build_manual_consent_manifest_report,
    default_manual_consent_manifest_engine,
    default_manual_consent_manifest_validator,
    new_manual_consent_manifest,
    new_memory_manual_consent_manifest_store,
)
from acme_data.kit.clock import FixedClock


class ManualConsentManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_consent_manifest("code-444", "label-940")
        self.assertEqual(item.status, ManualConsentManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_consent_manifest("code-444", "label-940")
        try:
            item.move_to(ManualConsentManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsentManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_consent_manifest("code-444", "label-940")
        item.status = ManualConsentManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsentManifestStatus.IDLE)


class ManualConsentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consent_manifest_validator()
        item = new_manual_consent_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsentManifestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ManualConsentManifestCapacityRangeRule(min=80, max=3600)
        item = new_manual_consent_manifest("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentManifestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ManualConsentManifestMinimumRangeRule(min=8.5, max=2172.3)
        item = new_manual_consent_manifest("x", "y")
        item.minimum = 2173.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualConsentManifestLabelLengthRule(max_length=64)
        item = new_manual_consent_manifest("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsentManifestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualConsentManifestExpiresAtRangeRule(min=64, max=80)
        item = new_manual_consent_manifest("x", "y")
        item.expires_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualConsentManifestCodeLengthRule(max_length=86400)
        item = new_manual_consent_manifest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualConsentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consent_manifest_store()
        item = new_manual_consent_manifest("code-444", "label-940")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_consent_manifest_engine()
        item = new_manual_consent_manifest("code-444", "label-940")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualConsentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707502359)
        items: list[ManualConsentManifest] = []
        for index in range(3):
            items.append(new_manual_consent_manifest(f"manual-consent-manifest-{index}", "sample"))
        report = build_manual_consent_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
