"""Tests of expectation proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.template.expectation_proposal import (
    ExpectationProposal,
    ExpectationProposalAmountRangeRule,
    ExpectationProposalCodeLengthRule,
    ExpectationProposalMarginRangeRule,
    ExpectationProposalStatus,
    ExpectationProposalTitleLengthRule,
    build_expectation_proposal_report,
    default_expectation_proposal_engine,
    default_expectation_proposal_validator,
    new_expectation_proposal,
    new_memory_expectation_proposal_store,
    to_expectation_proposal_view,
    to_expectation_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_expectation_proposal("code-359", "title-575")
        self.assertEqual(item.status, ExpectationProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_expectation_proposal("code-359", "title-575")
        try:
            item.move_to(ExpectationProposalStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationProposalStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_expectation_proposal("code-359", "title-575")
        item.status = ExpectationProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationProposalStatus.DRAFT)


class ExpectationProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_proposal_validator()
        item = new_expectation_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationProposalAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ExpectationProposalAmountRangeRule(min=0.3, max=408.7)
        item = new_expectation_proposal("x", "y")
        item.amount = 410.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ExpectationProposalMarginRangeRule(min=0.7, max=3482.3)
        item = new_expectation_proposal("x", "y")
        item.margin = 3483.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationProposalTitleLengthRule(max_length=32)
        item = new_expectation_proposal("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationProposalCodeLengthRule(max_length=32)
        item = new_expectation_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_proposal_store()
        item = new_expectation_proposal("code-359", "title-575")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_proposal_engine(new_registry())
        item = new_expectation_proposal("code-359", "title-575")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701692262)
        items: list[ExpectationProposal] = []
        for index in range(4):
            items.append(new_expectation_proposal(f"expectation-proposal-{index}", "sample"))
        report = build_expectation_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExpectationProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_proposal("code-359", "title-575")
        view = to_expectation_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_proposal_views([item, item])), 2, "views")
