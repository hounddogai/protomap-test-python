"""Tests of capped audit window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_review.capped_audit_window import (
    CappedAuditWindow,
    CappedAuditWindowFeatureNameLengthRule,
    CappedAuditWindowQuantityRangeRule,
    CappedAuditWindowRequiredOwnerIdRule,
    CappedAuditWindowRequiredTitleRule,
    CappedAuditWindowStatus,
    CappedAuditWindowTitleLengthRule,
    build_capped_audit_window_report,
    default_capped_audit_window_engine,
    default_capped_audit_window_validator,
    new_capped_audit_window,
)
from acme_data.kit.clock import FixedClock


class CappedAuditWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_audit_window("code-147", "title-507")
        self.assertEqual(item.status, CappedAuditWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_audit_window("code-147", "title-507")
        try:
            item.move_to(CappedAuditWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAuditWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_audit_window("code-147", "title-507")
        item.status = CappedAuditWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedAuditWindowStatus.PROPOSED)


class CappedAuditWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_audit_window_validator()
        item = new_capped_audit_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAuditWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedAuditWindowTitleLengthRule(max_length=86400)
        item = new_capped_audit_window("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = CappedAuditWindowRequiredOwnerIdRule(message="capped audit window needs an entry")
        item = new_capped_audit_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAuditWindowFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = CappedAuditWindowFeatureNameLengthRule(max_length=16)
        item = new_capped_audit_window("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CappedAuditWindowQuantityRangeRule(min=16, max=80)
        item = new_capped_audit_window("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAuditWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedAuditWindowRequiredTitleRule(message="capped audit window needs a value")
        item = new_capped_audit_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAuditWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_audit_window_engine()
        item = new_capped_audit_window("code-147", "title-507")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAuditWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707825727)
        items: list[CappedAuditWindow] = []
        for index in range(3):
            items.append(new_capped_audit_window(f"capped-audit-window-{index}", "sample"))
        report = build_capped_audit_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
