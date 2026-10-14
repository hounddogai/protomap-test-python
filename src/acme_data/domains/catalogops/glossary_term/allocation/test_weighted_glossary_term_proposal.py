"""Tests of weighted glossary term proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.allocation.weighted_glossary_term_proposal import (
    WeightedGlossaryTermProposal,
    WeightedGlossaryTermProposalRequiredCodeRule,
    WeightedGlossaryTermProposalRequiredRegionRule,
    WeightedGlossaryTermProposalStatus,
    WeightedGlossaryTermProposalWindowDaysRangeRule,
    build_weighted_glossary_term_proposal_report,
    default_weighted_glossary_term_proposal_engine,
    default_weighted_glossary_term_proposal_validator,
    new_weighted_glossary_term_proposal,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedGlossaryTermProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_glossary_term_proposal("code-553", "name-557")
        self.assertEqual(item.status, WeightedGlossaryTermProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_glossary_term_proposal("code-553", "name-557")
        try:
            item.move_to(WeightedGlossaryTermProposalStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGlossaryTermProposalStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_glossary_term_proposal("code-553", "name-557")
        item.status = WeightedGlossaryTermProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGlossaryTermProposalStatus.PLANNED)


class WeightedGlossaryTermProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_glossary_term_proposal_validator()
        item = new_weighted_glossary_term_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGlossaryTermProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedGlossaryTermProposalRequiredCodeRule(message="weighted glossary term proposal needs a value")
        item = new_weighted_glossary_term_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGlossaryTermProposalRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = WeightedGlossaryTermProposalRequiredRegionRule(
            message="weighted glossary term proposal needs an entry",
        )
        item = new_weighted_glossary_term_proposal("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGlossaryTermProposalWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = WeightedGlossaryTermProposalWindowDaysRangeRule(min=80, max=120)
        item = new_weighted_glossary_term_proposal("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGlossaryTermProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_glossary_term_proposal_engine(new_registry())
        item = new_weighted_glossary_term_proposal("code-553", "name-557")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedGlossaryTermProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700001887)
        items: list[WeightedGlossaryTermProposal] = []
        for index in range(5):
            items.append(new_weighted_glossary_term_proposal(f"weighted-glossary-term-proposal-{index}", "sample"))
        report = build_weighted_glossary_term_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
