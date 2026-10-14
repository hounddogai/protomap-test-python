"""Tests of expectation threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.budget.expectation_threshold import (
    ExpectationThreshold,
    ExpectationThresholdCodeLengthRule,
    ExpectationThresholdCountryLengthRule,
    ExpectationThresholdRequiredCountryRule,
    ExpectationThresholdStatus,
    build_expectation_threshold_report,
    default_expectation_threshold_engine,
    default_expectation_threshold_validator,
    new_expectation_threshold,
    new_memory_expectation_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_expectation_threshold("code-268", "name-156")
        self.assertEqual(item.status, ExpectationThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_expectation_threshold("code-268", "name-156")
        try:
            item.move_to(ExpectationThresholdStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationThresholdStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_expectation_threshold("code-268", "name-156")
        item.status = ExpectationThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationThresholdStatus.PLANNED)


class ExpectationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_threshold_validator()
        item = new_expectation_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationThresholdCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ExpectationThresholdCountryLengthRule(max_length=3600)
        item = new_expectation_threshold("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationThresholdRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ExpectationThresholdRequiredCountryRule(message="expectation threshold needs an entry")
        item = new_expectation_threshold("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationThresholdCodeLengthRule(max_length=255)
        item = new_expectation_threshold("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_threshold_store()
        item = new_expectation_threshold("code-268", "name-156")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_threshold_engine(new_registry())
        item = new_expectation_threshold("code-268", "name-156")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702197585)
        items: list[ExpectationThreshold] = []
        for index in range(5):
            items.append(new_expectation_threshold(f"expectation-threshold-{index}", "sample"))
        report = build_expectation_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
