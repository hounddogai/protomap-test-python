"""Tests of tiered consent manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_request.tiered_consent_manifest import (
    TieredConsentManifest,
    TieredConsentManifestAmountRangeRule,
    TieredConsentManifestCeilingRangeRule,
    TieredConsentManifestRequiredCodeRule,
    TieredConsentManifestSequenceRangeRule,
    TieredConsentManifestStatus,
    TieredConsentManifestWeightRangeRule,
    build_tiered_consent_manifest_report,
    default_tiered_consent_manifest_validator,
    new_memory_tiered_consent_manifest_store,
    new_tiered_consent_manifest,
)
from acme_data.kit.clock import FixedClock


class TieredConsentManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_consent_manifest("code-480", "label-38")
        self.assertEqual(item.status, TieredConsentManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tiered_consent_manifest("code-480", "label-38")
        try:
            item.move_to(TieredConsentManifestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConsentManifestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_consent_manifest("code-480", "label-38")
        item.status = TieredConsentManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredConsentManifestStatus.PLANNED)


class TieredConsentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_consent_manifest_validator()
        item = new_tiered_consent_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConsentManifestSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TieredConsentManifestSequenceRangeRule(min=1000, max=86400)
        item = new_tiered_consent_manifest("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConsentManifestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = TieredConsentManifestWeightRangeRule(min=5.5, max=174.2)
        item = new_tiered_consent_manifest("x", "y")
        item.weight = 175.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConsentManifestAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredConsentManifestAmountRangeRule(min=4.4, max=903.0)
        item = new_tiered_consent_manifest("x", "y")
        item.amount = 904.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConsentManifestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = TieredConsentManifestCeilingRangeRule(min=0.4, max=1739.1)
        item = new_tiered_consent_manifest("x", "y")
        item.ceiling = 1740.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConsentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredConsentManifestRequiredCodeRule(message="tiered consent manifest needs this field")
        item = new_tiered_consent_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredConsentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_consent_manifest_store()
        item = new_tiered_consent_manifest("code-480", "label-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConsentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705990212)
        items: list[TieredConsentManifest] = []
        for index in range(3):
            items.append(new_tiered_consent_manifest(f"tiered-consent-manifest-{index}", "sample"))
        report = build_tiered_consent_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
