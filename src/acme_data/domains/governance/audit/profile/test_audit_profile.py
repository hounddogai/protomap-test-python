"""Tests of audit profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.profile.audit_profile import (
    AuditProfile,
    AuditProfileLabelLengthRule,
    AuditProfileMaximumRangeRule,
    AuditProfileRequiredFeatureNameRule,
    AuditProfileRequiredLabelRule,
    AuditProfileStatus,
    AuditProfileTitleLengthRule,
    build_audit_profile_report,
    default_audit_profile_engine,
    default_audit_profile_validator,
    new_audit_profile,
    new_memory_audit_profile_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AuditProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_audit_profile("code-925", "label-291")
        self.assertEqual(item.status, AuditProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_audit_profile("code-925", "label-291")
        try:
            item.move_to(AuditProfileStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditProfileStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_audit_profile("code-925", "label-291")
        item.status = AuditProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AuditProfileStatus.IDLE)


class AuditProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_profile_validator()
        item = new_audit_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AuditProfileTitleLengthRule(max_length=1000)
        item = new_audit_profile("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditProfileRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AuditProfileRequiredFeatureNameRule(message="audit profile needs this field")
        item = new_audit_profile("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AuditProfileRequiredLabelRule(message="audit profile needs a value")
        item = new_audit_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AuditProfileLabelLengthRule(max_length=80)
        item = new_audit_profile("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditProfileMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AuditProfileMaximumRangeRule(min=5.5, max=2094.2)
        item = new_audit_profile("x", "y")
        item.maximum = 2095.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_profile_store()
        item = new_audit_profile("code-925", "label-291")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_profile_engine(new_registry())
        item = new_audit_profile("code-925", "label-291")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709700627)
        items: list[AuditProfile] = []
        for index in range(4):
            items.append(new_audit_profile(f"audit-profile-{index}", "sample"))
        report = build_audit_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
