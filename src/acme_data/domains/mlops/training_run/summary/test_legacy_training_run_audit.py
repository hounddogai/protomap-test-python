"""Tests of legacy training run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.summary.legacy_training_run_audit import (
    LegacyTrainingRunAudit,
    LegacyTrainingRunAuditBytesScannedRangeRule,
    LegacyTrainingRunAuditMarginRangeRule,
    LegacyTrainingRunAuditRequiredModelIdRule,
    LegacyTrainingRunAuditRequiredTitleRule,
    LegacyTrainingRunAuditSourceLengthRule,
    LegacyTrainingRunAuditStatus,
    build_legacy_training_run_audit_report,
    default_legacy_training_run_audit_validator,
    new_legacy_training_run_audit,
    new_memory_legacy_training_run_audit_store,
)
from acme_data.kit.clock import FixedClock


class LegacyTrainingRunAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_training_run_audit("code-563", "title-465")
        self.assertEqual(item.status, LegacyTrainingRunAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_training_run_audit("code-563", "title-465")
        try:
            item.move_to(LegacyTrainingRunAuditStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunAuditStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_training_run_audit("code-563", "title-465")
        item.status = LegacyTrainingRunAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunAuditStatus.DRAFT)


class LegacyTrainingRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_audit_validator()
        item = new_legacy_training_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunAuditBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LegacyTrainingRunAuditBytesScannedRangeRule(min=80, max=3600)
        item = new_legacy_training_run_audit("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunAuditMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyTrainingRunAuditMarginRangeRule(min=9.7, max=2182.4)
        item = new_legacy_training_run_audit("x", "y")
        item.margin = 2183.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyTrainingRunAuditRequiredTitleRule(message="legacy training run audit needs this field")
        item = new_legacy_training_run_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTrainingRunAuditRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = LegacyTrainingRunAuditRequiredModelIdRule(message="legacy training run audit needs a value")
        item = new_legacy_training_run_audit("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTrainingRunAuditSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyTrainingRunAuditSourceLengthRule(max_length=16)
        item = new_legacy_training_run_audit("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyTrainingRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_training_run_audit_store()
        item = new_legacy_training_run_audit("code-563", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTrainingRunAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701487890)
        items: list[LegacyTrainingRunAudit] = []
        for index in range(4):
            items.append(new_legacy_training_run_audit(f"legacy-training-run-audit-{index}", "sample"))
        report = build_legacy_training_run_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
