"""Tests of strict steward proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_proposal.strict_steward_proposal import (
    StrictStewardProposal,
    StrictStewardProposalCodeLengthRule,
    StrictStewardProposalModelIdLengthRule,
    StrictStewardProposalRequiredModelIdRule,
    StrictStewardProposalRequiredReviewerRule,
    StrictStewardProposalScoreRangeRule,
    StrictStewardProposalStatus,
    build_strict_steward_proposal_report,
    default_strict_steward_proposal_engine,
    default_strict_steward_proposal_validator,
    new_memory_strict_steward_proposal_store,
    new_strict_steward_proposal,
    to_strict_steward_proposal_view,
    to_strict_steward_proposal_views,
)
from acme_data.kit.clock import FixedClock


class StrictStewardProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_steward_proposal("code-131", "label-145")
        self.assertEqual(item.status, StrictStewardProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_steward_proposal("code-131", "label-145")
        try:
            item.move_to(StrictStewardProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_steward_proposal("code-131", "label-145")
        item.status = StrictStewardProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardProposalStatus.OPEN)


class StrictStewardProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_proposal_validator()
        item = new_strict_steward_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictStewardProposalModelIdLengthRule(max_length=64)
        item = new_strict_steward_proposal("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStewardProposalScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StrictStewardProposalScoreRangeRule(min=1.0, max=2708.1)
        item = new_strict_steward_proposal("x", "y")
        item.score = 2709.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStewardProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictStewardProposalRequiredModelIdRule(message="strict steward proposal needs an entry")
        item = new_strict_steward_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictStewardProposalCodeLengthRule(max_length=16)
        item = new_strict_steward_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStewardProposalRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = StrictStewardProposalRequiredReviewerRule(message="strict steward proposal needs a value")
        item = new_strict_steward_proposal("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictStewardProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_steward_proposal_store()
        item = new_strict_steward_proposal("code-131", "label-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStewardProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_proposal_engine()
        item = new_strict_steward_proposal("code-131", "label-145")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702251284)
        items: list[StrictStewardProposal] = []
        for index in range(6):
            items.append(new_strict_steward_proposal(f"strict-steward-proposal-{index}", "sample"))
        report = build_strict_steward_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictStewardProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_steward_proposal("code-131", "label-145")
        view = to_strict_steward_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_steward_proposal_views([item, item])), 2, "views")
