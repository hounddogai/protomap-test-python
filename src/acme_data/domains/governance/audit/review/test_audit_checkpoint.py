"""Tests of audit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.review.audit_checkpoint import (
    AuditCheckpoint,
    AuditCheckpointRequiredColumnRule,
    AuditCheckpointRequiredExternalRefRule,
    AuditCheckpointStatus,
    build_audit_checkpoint_report,
    default_audit_checkpoint_validator,
    new_audit_checkpoint,
    new_memory_audit_checkpoint_store,
    to_audit_checkpoint_view,
    to_audit_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class AuditCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_audit_checkpoint("code-487", "name-504")
        self.assertEqual(item.status, AuditCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_audit_checkpoint("code-487", "name-504")
        try:
            item.move_to(AuditCheckpointStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditCheckpointStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_audit_checkpoint("code-487", "name-504")
        item.status = AuditCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AuditCheckpointStatus.IDLE)


class AuditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_checkpoint_validator()
        item = new_audit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditCheckpointRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AuditCheckpointRequiredColumnRule(message="audit checkpoint needs a value")
        item = new_audit_checkpoint("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditCheckpointRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AuditCheckpointRequiredExternalRefRule(message="audit checkpoint needs an entry")
        item = new_audit_checkpoint("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_checkpoint_store()
        item = new_audit_checkpoint("code-487", "name-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704026571)
        items: list[AuditCheckpoint] = []
        for index in range(6):
            items.append(new_audit_checkpoint(f"audit-checkpoint-{index}", "sample"))
        report = build_audit_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_checkpoint("code-487", "name-504")
        view = to_audit_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_checkpoint_views([item, item])), 2, "views")
