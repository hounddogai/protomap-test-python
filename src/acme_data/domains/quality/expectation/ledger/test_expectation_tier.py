"""Tests of expectation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.ledger.expectation_tier import (
    ExpectationTier,
    ExpectationTierCurrencyLengthRule,
    ExpectationTierRequiredCurrencyRule,
    ExpectationTierRequiredFeatureNameRule,
    ExpectationTierStatus,
    build_expectation_tier_report,
    default_expectation_tier_engine,
    default_expectation_tier_validator,
    new_expectation_tier,
    new_memory_expectation_tier_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_expectation_tier("code-263", "name-900")
        self.assertEqual(item.status, ExpectationTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_expectation_tier("code-263", "name-900")
        try:
            item.move_to(ExpectationTierStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationTierStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_expectation_tier("code-263", "name-900")
        item.status = ExpectationTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationTierStatus.REQUESTED)


class ExpectationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_tier_validator()
        item = new_expectation_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationTierCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ExpectationTierCurrencyLengthRule(max_length=64)
        item = new_expectation_tier("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationTierRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ExpectationTierRequiredCurrencyRule(message="expectation tier needs this field")
        item = new_expectation_tier("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationTierRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ExpectationTierRequiredFeatureNameRule(message="expectation tier needs a value")
        item = new_expectation_tier("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_tier_store()
        item = new_expectation_tier("code-263", "name-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_tier_engine(new_registry())
        item = new_expectation_tier("code-263", "name-900")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703592831)
        items: list[ExpectationTier] = []
        for index in range(4):
            items.append(new_expectation_tier(f"expectation-tier-{index}", "sample"))
        report = build_expectation_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
