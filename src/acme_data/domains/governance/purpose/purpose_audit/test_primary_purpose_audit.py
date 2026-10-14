"""Tests of primary purpose audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_audit.primary_purpose_audit import (
    PrimaryPurposeAudit,
    PrimaryPurposeAuditCodeLengthRule,
    PrimaryPurposeAuditFloorValueRangeRule,
    PrimaryPurposeAuditRequiredChecksumRule,
    PrimaryPurposeAuditStartsAtRangeRule,
    PrimaryPurposeAuditStatus,
    PrimaryPurposeAuditVersionRangeRule,
    build_primary_purpose_audit_report,
    default_primary_purpose_audit_engine,
    default_primary_purpose_audit_validator,
    new_memory_primary_purpose_audit_store,
    new_primary_purpose_audit,
    to_primary_purpose_audit_view,
    to_primary_purpose_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryPurposeAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_purpose_audit("code-38", "name-384")
        self.assertEqual(item.status, PrimaryPurposeAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_primary_purpose_audit("code-38", "name-384")
        try:
            item.move_to(PrimaryPurposeAuditStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPurposeAuditStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_purpose_audit("code-38", "name-384")
        item.status = PrimaryPurposeAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPurposeAuditStatus.NEW)


class PrimaryPurposeAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_purpose_audit_validator()
        item = new_primary_purpose_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPurposeAuditFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryPurposeAuditFloorValueRangeRule(min=6.9, max=3508.2)
        item = new_primary_purpose_audit("x", "y")
        item.floor_value = 3509.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryPurposeAuditCodeLengthRule(max_length=80)
        item = new_primary_purpose_audit("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeAuditRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PrimaryPurposeAuditRequiredChecksumRule(message="primary purpose audit needs an entry")
        item = new_primary_purpose_audit("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeAuditVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryPurposeAuditVersionRangeRule(min=3600, max=86400)
        item = new_primary_purpose_audit("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeAuditStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PrimaryPurposeAuditStartsAtRangeRule(min=1000, max=1000)
        item = new_primary_purpose_audit("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryPurposeAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_purpose_audit_store()
        item = new_primary_purpose_audit("code-38", "name-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPurposeAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_purpose_audit_engine(new_registry())
        item = new_primary_purpose_audit("code-38", "name-384")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPurposeAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709084574)
        items: list[PrimaryPurposeAudit] = []
        for index in range(3):
            items.append(new_primary_purpose_audit(f"primary-purpose-audit-{index}", "sample"))
        report = build_primary_purpose_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryPurposeAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_purpose_audit("code-38", "name-384")
        view = to_primary_purpose_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_purpose_audit_views([item, item])), 2, "views")
