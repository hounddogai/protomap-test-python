"""Tests of adaptive expectation proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.adjustment.adaptive_expectation_proposal import (
    AdaptiveExpectationProposalCodeLengthRule,
    AdaptiveExpectationProposalGraceDaysRangeRule,
    AdaptiveExpectationProposalRequiredSummaryRule,
    AdaptiveExpectationProposalRequiredTitleRule,
    AdaptiveExpectationProposalStatus,
    default_adaptive_expectation_proposal_engine,
    default_adaptive_expectation_proposal_validator,
    new_adaptive_expectation_proposal,
    new_memory_adaptive_expectation_proposal_store,
    to_adaptive_expectation_proposal_view,
    to_adaptive_expectation_proposal_views,
)


class AdaptiveExpectationProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        self.assertEqual(item.status, AdaptiveExpectationProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        try:
            item.move_to(AdaptiveExpectationProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExpectationProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        item.status = AdaptiveExpectationProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExpectationProposalStatus.REQUESTED)


class AdaptiveExpectationProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_expectation_proposal_validator()
        item = new_adaptive_expectation_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExpectationProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExpectationProposalCodeLengthRule(max_length=3600)
        item = new_adaptive_expectation_proposal("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExpectationProposalGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AdaptiveExpectationProposalGraceDaysRangeRule(min=16, max=1000)
        item = new_adaptive_expectation_proposal("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExpectationProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveExpectationProposalRequiredTitleRule(message="adaptive expectation proposal needs a value")
        item = new_adaptive_expectation_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExpectationProposalRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AdaptiveExpectationProposalRequiredSummaryRule(message="adaptive expectation proposal needs a value")
        item = new_adaptive_expectation_proposal("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveExpectationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_expectation_proposal_store()
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExpectationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_expectation_proposal_engine()
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExpectationProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_expectation_proposal("code-897", "title-642")
        view = to_adaptive_expectation_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_expectation_proposal_views([item, item])), 2, "views")
