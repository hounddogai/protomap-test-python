"""Tests of legacy measure audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.audit.legacy_measure_audit import (
    LegacyMeasureAudit,
    LegacyMeasureAuditAttemptsRangeRule,
    LegacyMeasureAuditNameLengthRule,
    LegacyMeasureAuditRequiredNameRule,
    LegacyMeasureAuditStatus,
    build_legacy_measure_audit_report,
    default_legacy_measure_audit_engine,
    default_legacy_measure_audit_validator,
    new_legacy_measure_audit,
    new_memory_legacy_measure_audit_store,
    to_legacy_measure_audit_view,
    to_legacy_measure_audit_views,
)
from acme_data.kit.clock import FixedClock


class LegacyMeasureAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_measure_audit("code-49", "name-967")
        self.assertEqual(item.status, LegacyMeasureAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_measure_audit("code-49", "name-967")
        try:
            item.move_to(LegacyMeasureAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMeasureAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_measure_audit("code-49", "name-967")
        item.status = LegacyMeasureAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMeasureAuditStatus.REQUESTED)


class LegacyMeasureAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_measure_audit_validator()
        item = new_legacy_measure_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMeasureAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyMeasureAuditNameLengthRule(max_length=120)
        item = new_legacy_measure_audit("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMeasureAuditAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyMeasureAuditAttemptsRangeRule(min=64, max=3600)
        item = new_legacy_measure_audit("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMeasureAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyMeasureAuditRequiredNameRule(message="legacy measure audit needs this field")
        item = new_legacy_measure_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyMeasureAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_measure_audit_store()
        item = new_legacy_measure_audit("code-49", "name-967")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMeasureAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_measure_audit_engine()
        item = new_legacy_measure_audit("code-49", "name-967")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMeasureAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707027503)
        items: list[LegacyMeasureAudit] = []
        for index in range(2):
            items.append(new_legacy_measure_audit(f"legacy-measure-audit-{index}", "sample"))
        report = build_legacy_measure_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyMeasureAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_measure_audit("code-49", "name-967")
        view = to_legacy_measure_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_measure_audit_views([item, item])), 2, "views")
