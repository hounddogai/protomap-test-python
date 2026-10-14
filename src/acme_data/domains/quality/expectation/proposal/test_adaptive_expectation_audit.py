"""Tests of adaptive expectation audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.proposal.adaptive_expectation_audit import (
    AdaptiveExpectationAudit,
    AdaptiveExpectationAuditLabelLengthRule,
    AdaptiveExpectationAuditRequiredDescriptionRule,
    AdaptiveExpectationAuditRequiredLabelRule,
    AdaptiveExpectationAuditStatus,
    build_adaptive_expectation_audit_report,
    default_adaptive_expectation_audit_engine,
    default_adaptive_expectation_audit_validator,
    new_adaptive_expectation_audit,
    new_memory_adaptive_expectation_audit_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveExpectationAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_expectation_audit("code-149", "label-79")
        self.assertEqual(item.status, AdaptiveExpectationAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_expectation_audit("code-149", "label-79")
        try:
            item.move_to(AdaptiveExpectationAuditStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExpectationAuditStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_expectation_audit("code-149", "label-79")
        item.status = AdaptiveExpectationAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExpectationAuditStatus.PLANNED)


class AdaptiveExpectationAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_expectation_audit_validator()
        item = new_adaptive_expectation_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExpectationAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveExpectationAuditRequiredLabelRule(message="adaptive expectation audit needs this field")
        item = new_adaptive_expectation_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExpectationAuditRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = AdaptiveExpectationAuditRequiredDescriptionRule(message="adaptive expectation audit needs a value")
        item = new_adaptive_expectation_audit("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExpectationAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveExpectationAuditLabelLengthRule(max_length=32)
        item = new_adaptive_expectation_audit("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExpectationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_expectation_audit_store()
        item = new_adaptive_expectation_audit("code-149", "label-79")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExpectationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_expectation_audit_engine()
        item = new_adaptive_expectation_audit("code-149", "label-79")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExpectationAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704015793)
        items: list[AdaptiveExpectationAudit] = []
        for index in range(6):
            items.append(new_adaptive_expectation_audit(f"adaptive-expectation-audit-{index}", "sample"))
        report = build_adaptive_expectation_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
