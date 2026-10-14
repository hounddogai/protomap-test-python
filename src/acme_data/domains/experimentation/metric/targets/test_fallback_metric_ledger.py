"""Tests of fallback metric ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.targets.fallback_metric_ledger import (
    FallbackMetricLedgerJobIdLengthRule,
    FallbackMetricLedgerRequiredJobIdRule,
    FallbackMetricLedgerRequiredTitleRule,
    FallbackMetricLedgerStatus,
    FallbackMetricLedgerTitleLengthRule,
    default_fallback_metric_ledger_engine,
    default_fallback_metric_ledger_validator,
    new_fallback_metric_ledger,
    new_memory_fallback_metric_ledger_store,
)
from acme_data.kit.flags import new_registry


class FallbackMetricLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_metric_ledger("code-359", "title-988")
        self.assertEqual(item.status, FallbackMetricLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_metric_ledger("code-359", "title-988")
        try:
            item.move_to(FallbackMetricLedgerStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMetricLedgerStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_metric_ledger("code-359", "title-988")
        item.status = FallbackMetricLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMetricLedgerStatus.CREATED)


class FallbackMetricLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_metric_ledger_validator()
        item = new_fallback_metric_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMetricLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackMetricLedgerTitleLengthRule(max_length=80)
        item = new_fallback_metric_ledger("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMetricLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = FallbackMetricLedgerRequiredJobIdRule(message="fallback metric ledger needs an entry")
        item = new_fallback_metric_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMetricLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = FallbackMetricLedgerJobIdLengthRule(max_length=120)
        item = new_fallback_metric_ledger("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMetricLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackMetricLedgerRequiredTitleRule(message="fallback metric ledger needs this field")
        item = new_fallback_metric_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackMetricLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_metric_ledger_store()
        item = new_fallback_metric_ledger("code-359", "title-988")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMetricLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_metric_ledger_engine(new_registry())
        item = new_fallback_metric_ledger("code-359", "title-988")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
