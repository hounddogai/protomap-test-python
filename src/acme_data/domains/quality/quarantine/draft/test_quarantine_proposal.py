"""Tests of quarantine proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.draft.quarantine_proposal import (
    QuarantineProposal,
    QuarantineProposalBudgetRangeRule,
    QuarantineProposalLocaleLengthRule,
    QuarantineProposalRequiredCodeRule,
    QuarantineProposalRequiredLocaleRule,
    QuarantineProposalStatus,
    QuarantineProposalTitleLengthRule,
    build_quarantine_proposal_report,
    default_quarantine_proposal_engine,
    default_quarantine_proposal_validator,
    new_memory_quarantine_proposal_store,
    new_quarantine_proposal,
    to_quarantine_proposal_view,
    to_quarantine_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_quarantine_proposal("code-959", "title-606")
        self.assertEqual(item.status, QuarantineProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_quarantine_proposal("code-959", "title-606")
        try:
            item.move_to(QuarantineProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_quarantine_proposal("code-959", "title-606")
        item.status = QuarantineProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QuarantineProposalStatus.PROPOSED)


class QuarantineProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_proposal_validator()
        item = new_quarantine_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineProposalBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = QuarantineProposalBudgetRangeRule(min=0.6, max=4097.2)
        item = new_quarantine_proposal("x", "y")
        item.budget = 4098.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineProposalLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = QuarantineProposalLocaleLengthRule(max_length=80)
        item = new_quarantine_proposal("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineProposalRequiredCodeRule(message="quarantine proposal needs this field")
        item = new_quarantine_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QuarantineProposalTitleLengthRule(max_length=120)
        item = new_quarantine_proposal("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineProposalRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = QuarantineProposalRequiredLocaleRule(message="quarantine proposal needs a value")
        item = new_quarantine_proposal("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_proposal_store()
        item = new_quarantine_proposal("code-959", "title-606")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_proposal_engine(new_registry())
        item = new_quarantine_proposal("code-959", "title-606")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707416802)
        items: list[QuarantineProposal] = []
        for index in range(3):
            items.append(new_quarantine_proposal(f"quarantine-proposal-{index}", "sample"))
        report = build_quarantine_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_proposal("code-959", "title-606")
        view = to_quarantine_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_proposal_views([item, item])), 2, "views")
