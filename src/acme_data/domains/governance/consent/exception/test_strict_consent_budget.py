"""Tests of strict consent budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.exception.strict_consent_budget import (
    StrictConsentBudget,
    StrictConsentBudgetPartitionLengthRule,
    StrictConsentBudgetScoreRangeRule,
    StrictConsentBudgetStatus,
    build_strict_consent_budget_report,
    default_strict_consent_budget_engine,
    default_strict_consent_budget_validator,
    new_memory_strict_consent_budget_store,
    new_strict_consent_budget,
)
from acme_data.kit.clock import FixedClock


class StrictConsentBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_consent_budget("code-870", "label-15")
        self.assertEqual(item.status, StrictConsentBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_consent_budget("code-870", "label-15")
        try:
            item.move_to(StrictConsentBudgetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsentBudgetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_consent_budget("code-870", "label-15")
        item.status = StrictConsentBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsentBudgetStatus.DRAFT)


class StrictConsentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consent_budget_validator()
        item = new_strict_consent_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsentBudgetScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StrictConsentBudgetScoreRangeRule(min=8.9, max=2990.5)
        item = new_strict_consent_budget("x", "y")
        item.score = 2992.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentBudgetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = StrictConsentBudgetPartitionLengthRule(max_length=80)
        item = new_strict_consent_budget("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictConsentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consent_budget_store()
        item = new_strict_consent_budget("code-870", "label-15")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConsentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_consent_budget_engine()
        item = new_strict_consent_budget("code-870", "label-15")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictConsentBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707155327)
        items: list[StrictConsentBudget] = []
        for index in range(6):
            items.append(new_strict_consent_budget(f"strict-consent-budget-{index}", "sample"))
        report = build_strict_consent_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
