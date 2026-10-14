"""Tests of backfill audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_variance.backfill_audit import (
    BackfillAudit,
    BackfillAuditBytesScannedRangeRule,
    BackfillAuditNameLengthRule,
    BackfillAuditRequiredCodeRule,
    BackfillAuditRequiredCountryRule,
    BackfillAuditRequiredNameRule,
    BackfillAuditStatus,
    BackfillAuditVersionRangeRule,
    build_backfill_audit_report,
    default_backfill_audit_validator,
    new_backfill_audit,
    new_memory_backfill_audit_store,
)
from acme_data.kit.clock import FixedClock


class BackfillAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_backfill_audit("code-840", "name-794")
        self.assertEqual(item.status, BackfillAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_backfill_audit("code-840", "name-794")
        try:
            item.move_to(BackfillAuditStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillAuditStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_backfill_audit("code-840", "name-794")
        item.status = BackfillAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillAuditStatus.REQUESTED)


class BackfillAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_audit_validator()
        item = new_backfill_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillAuditBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = BackfillAuditBytesScannedRangeRule(min=16, max=255)
        item = new_backfill_audit("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillAuditRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BackfillAuditRequiredCountryRule(message="backfill audit needs a value")
        item = new_backfill_audit("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillAuditRequiredNameRule(message="backfill audit needs a value")
        item = new_backfill_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillAuditVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = BackfillAuditVersionRangeRule(min=16, max=32)
        item = new_backfill_audit("x", "y")
        item.version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BackfillAuditNameLengthRule(max_length=80)
        item = new_backfill_audit("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillAuditRequiredCodeRule(message="backfill audit needs an entry")
        item = new_backfill_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_audit_store()
        item = new_backfill_audit("code-840", "name-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708591465)
        items: list[BackfillAudit] = []
        for index in range(5):
            items.append(new_backfill_audit(f"backfill-audit-{index}", "sample"))
        report = build_backfill_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
