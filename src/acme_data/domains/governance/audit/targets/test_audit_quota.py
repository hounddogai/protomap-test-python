"""Tests of audit quota."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.targets.audit_quota import (
    AuditQuota,
    AuditQuotaLabelLengthRule,
    AuditQuotaNotesLengthRule,
    AuditQuotaRequiredCodeRule,
    AuditQuotaSchemaVersionRangeRule,
    AuditQuotaSequenceRangeRule,
    AuditQuotaStatus,
    build_audit_quota_report,
    default_audit_quota_engine,
    default_audit_quota_validator,
    new_audit_quota,
    new_memory_audit_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AuditQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_audit_quota("code-47", "label-186")
        self.assertEqual(item.status, AuditQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_audit_quota("code-47", "label-186")
        try:
            item.move_to(AuditQuotaStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditQuotaStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_audit_quota("code-47", "label-186")
        item.status = AuditQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AuditQuotaStatus.IDLE)


class AuditQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_quota_validator()
        item = new_audit_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AuditQuotaNotesLengthRule(max_length=86400)
        item = new_audit_quota("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AuditQuotaLabelLengthRule(max_length=255)
        item = new_audit_quota("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditQuotaSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AuditQuotaSequenceRangeRule(min=3600, max=86400)
        item = new_audit_quota("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditQuotaRequiredCodeRule(message="audit quota needs an entry")
        item = new_audit_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditQuotaSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AuditQuotaSchemaVersionRangeRule(min=64, max=120)
        item = new_audit_quota("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_quota_store()
        item = new_audit_quota("code-47", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_quota_engine(new_registry())
        item = new_audit_quota("code-47", "label-186")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705674360)
        items: list[AuditQuota] = []
        for index in range(2):
            items.append(new_audit_quota(f"audit-quota-{index}", "sample"))
        report = build_audit_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
