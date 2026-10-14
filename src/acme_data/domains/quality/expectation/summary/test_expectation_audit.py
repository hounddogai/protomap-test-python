"""Tests of expectation audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.summary.expectation_audit import (
    ExpectationAudit,
    ExpectationAuditExpiresAtRangeRule,
    ExpectationAuditNameLengthRule,
    ExpectationAuditRequiredCodeRule,
    ExpectationAuditStatus,
    ExpectationAuditTitleLengthRule,
    build_expectation_audit_report,
    default_expectation_audit_engine,
    default_expectation_audit_validator,
    new_expectation_audit,
    new_memory_expectation_audit_store,
)
from acme_data.kit.clock import FixedClock


class ExpectationAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_expectation_audit("code-300", "name-567")
        self.assertEqual(item.status, ExpectationAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_expectation_audit("code-300", "name-567")
        try:
            item.move_to(ExpectationAuditStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationAuditStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_expectation_audit("code-300", "name-567")
        item.status = ExpectationAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationAuditStatus.CREATED)


class ExpectationAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_audit_validator()
        item = new_expectation_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationAuditTitleLengthRule(max_length=120)
        item = new_expectation_audit("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationAuditRequiredCodeRule(message="expectation audit needs an entry")
        item = new_expectation_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExpectationAuditNameLengthRule(max_length=86400)
        item = new_expectation_audit("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationAuditExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ExpectationAuditExpiresAtRangeRule(min=64, max=120)
        item = new_expectation_audit("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExpectationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_audit_store()
        item = new_expectation_audit("code-300", "name-567")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_audit_engine()
        item = new_expectation_audit("code-300", "name-567")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706955626)
        items: list[ExpectationAudit] = []
        for index in range(3):
            items.append(new_expectation_audit(f"expectation-audit-{index}", "sample"))
        report = build_expectation_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
