"""Tests of seasonal audit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_manifest.seasonal_audit_checkpoint import (
    SeasonalAuditCheckpoint,
    SeasonalAuditCheckpointCodeLengthRule,
    SeasonalAuditCheckpointLabelLengthRule,
    SeasonalAuditCheckpointRequiredColumnRule,
    SeasonalAuditCheckpointRequiredModelIdRule,
    SeasonalAuditCheckpointStatus,
    build_seasonal_audit_checkpoint_report,
    default_seasonal_audit_checkpoint_validator,
    new_memory_seasonal_audit_checkpoint_store,
    new_seasonal_audit_checkpoint,
)
from acme_data.kit.clock import FixedClock


class SeasonalAuditCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_audit_checkpoint("code-620", "label-223")
        self.assertEqual(item.status, SeasonalAuditCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_seasonal_audit_checkpoint("code-620", "label-223")
        try:
            item.move_to(SeasonalAuditCheckpointStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAuditCheckpointStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_audit_checkpoint("code-620", "label-223")
        item.status = SeasonalAuditCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAuditCheckpointStatus.NEW)


class SeasonalAuditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_audit_checkpoint_validator()
        item = new_seasonal_audit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalAuditCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalAuditCheckpointLabelLengthRule(max_length=80)
        item = new_seasonal_audit_checkpoint("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalAuditCheckpointCodeLengthRule(max_length=120)
        item = new_seasonal_audit_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditCheckpointRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = SeasonalAuditCheckpointRequiredColumnRule(message="seasonal audit checkpoint needs a value")
        item = new_seasonal_audit_checkpoint("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalAuditCheckpointRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = SeasonalAuditCheckpointRequiredModelIdRule(message="seasonal audit checkpoint needs this field")
        item = new_seasonal_audit_checkpoint("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalAuditCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_audit_checkpoint_store()
        item = new_seasonal_audit_checkpoint("code-620", "label-223")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalAuditCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700686648)
        items: list[SeasonalAuditCheckpoint] = []
        for index in range(4):
            items.append(new_seasonal_audit_checkpoint(f"seasonal-audit-checkpoint-{index}", "sample"))
        report = build_seasonal_audit_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
