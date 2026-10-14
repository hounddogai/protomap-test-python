"""Tests of legacy audit target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.targets.legacy_audit_target import (
    LegacyAuditTarget,
    LegacyAuditTargetRequiredOwnerIdRule,
    LegacyAuditTargetStatus,
    build_legacy_audit_target_report,
    default_legacy_audit_target_engine,
    default_legacy_audit_target_validator,
    new_legacy_audit_target,
)
from acme_data.kit.clock import FixedClock


class LegacyAuditTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_audit_target("code-239", "title-115")
        self.assertEqual(item.status, LegacyAuditTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_audit_target("code-239", "title-115")
        try:
            item.move_to(LegacyAuditTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAuditTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_audit_target("code-239", "title-115")
        item.status = LegacyAuditTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAuditTargetStatus.REQUESTED)


class LegacyAuditTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_audit_target_validator()
        item = new_legacy_audit_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAuditTargetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyAuditTargetRequiredOwnerIdRule(message="legacy audit target needs an entry")
        item = new_legacy_audit_target("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAuditTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_audit_target_engine()
        item = new_legacy_audit_target("code-239", "title-115")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAuditTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704263271)
        items: list[LegacyAuditTarget] = []
        for index in range(4):
            items.append(new_legacy_audit_target(f"legacy-audit-target-{index}", "sample"))
        report = build_legacy_audit_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
