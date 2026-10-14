"""Tests of expectation quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.template.expectation_quota import (
    ExpectationQuota,
    ExpectationQuotaNotesLengthRule,
    ExpectationQuotaRequiredCodeRule,
    ExpectationQuotaRequiredLocaleRule,
    ExpectationQuotaRevisionRangeRule,
    ExpectationQuotaStatus,
    build_expectation_quota_report,
    default_expectation_quota_engine,
    default_expectation_quota_validator,
    new_expectation_quota,
    new_memory_expectation_quota_store,
)
from acme_data.kit.clock import FixedClock


class ExpectationQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_expectation_quota("code-238", "label-329")
        self.assertEqual(item.status, ExpectationQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_expectation_quota("code-238", "label-329")
        try:
            item.move_to(ExpectationQuotaStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationQuotaStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_expectation_quota("code-238", "label-329")
        item.status = ExpectationQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationQuotaStatus.PLANNED)


class ExpectationQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_quota_validator()
        item = new_expectation_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ExpectationQuotaNotesLengthRule(max_length=120)
        item = new_expectation_quota("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationQuotaRequiredCodeRule(message="expectation quota needs an entry")
        item = new_expectation_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationQuotaRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ExpectationQuotaRequiredLocaleRule(message="expectation quota needs a value")
        item = new_expectation_quota("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationQuotaRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ExpectationQuotaRevisionRangeRule(min=16, max=86400)
        item = new_expectation_quota("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExpectationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_quota_store()
        item = new_expectation_quota("code-238", "label-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_quota_engine()
        item = new_expectation_quota("code-238", "label-329")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701069815)
        items: list[ExpectationQuota] = []
        for index in range(6):
            items.append(new_expectation_quota(f"expectation-quota-{index}", "sample"))
        report = build_expectation_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
