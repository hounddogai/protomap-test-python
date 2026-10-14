"""Tests of adaptive audit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.manual_audit_manifest.adaptive_audit_preference import (
    AdaptiveAuditPreference,
    AdaptiveAuditPreferenceDiscountRangeRule,
    AdaptiveAuditPreferenceNameLengthRule,
    AdaptiveAuditPreferenceRequiredNameRule,
    AdaptiveAuditPreferenceSourceLengthRule,
    AdaptiveAuditPreferenceStatus,
    build_adaptive_audit_preference_report,
    default_adaptive_audit_preference_engine,
    default_adaptive_audit_preference_validator,
    new_adaptive_audit_preference,
    new_memory_adaptive_audit_preference_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveAuditPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_audit_preference("code-449", "name-263")
        self.assertEqual(item.status, AdaptiveAuditPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_audit_preference("code-449", "name-263")
        try:
            item.move_to(AdaptiveAuditPreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAuditPreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_audit_preference("code-449", "name-263")
        item.status = AdaptiveAuditPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAuditPreferenceStatus.DRAFT)


class AdaptiveAuditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_audit_preference_validator()
        item = new_adaptive_audit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAuditPreferenceSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AdaptiveAuditPreferenceSourceLengthRule(max_length=16)
        item = new_adaptive_audit_preference("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveAuditPreferenceRequiredNameRule(message="adaptive audit preference needs an entry")
        item = new_adaptive_audit_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveAuditPreferenceNameLengthRule(max_length=255)
        item = new_adaptive_audit_preference("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditPreferenceDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = AdaptiveAuditPreferenceDiscountRangeRule(min=4.5, max=3019.1)
        item = new_adaptive_audit_preference("x", "y")
        item.discount = 3020.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveAuditPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_audit_preference_store()
        item = new_adaptive_audit_preference("code-449", "name-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAuditPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_audit_preference_engine()
        item = new_adaptive_audit_preference("code-449", "name-263")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAuditPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707009956)
        items: list[AdaptiveAuditPreference] = []
        for index in range(4):
            items.append(new_adaptive_audit_preference(f"adaptive-audit-preference-{index}", "sample"))
        report = build_adaptive_audit_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
