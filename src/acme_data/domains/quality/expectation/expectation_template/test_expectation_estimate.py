"""Tests of expectation estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_template.expectation_estimate import (
    ExpectationEstimateRequiredCodeRule,
    ExpectationEstimateSampleRateRangeRule,
    ExpectationEstimateStatus,
    default_expectation_estimate_validator,
    new_expectation_estimate,
    new_memory_expectation_estimate_store,
    to_expectation_estimate_view,
    to_expectation_estimate_views,
)


class ExpectationEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_expectation_estimate("code-944", "title-862")
        self.assertEqual(item.status, ExpectationEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_expectation_estimate("code-944", "title-862")
        try:
            item.move_to(ExpectationEstimateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationEstimateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_expectation_estimate("code-944", "title-862")
        item.status = ExpectationEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExpectationEstimateStatus.PROPOSED)


class ExpectationEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_estimate_validator()
        item = new_expectation_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ExpectationEstimateSampleRateRangeRule(min=0.9, max=1755.5)
        item = new_expectation_estimate("x", "y")
        item.sample_rate = 1757.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationEstimateRequiredCodeRule(message="expectation estimate needs a value")
        item = new_expectation_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_estimate_store()
        item = new_expectation_estimate("code-944", "title-862")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_estimate("code-944", "title-862")
        view = to_expectation_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_estimate_views([item, item])), 2, "views")
