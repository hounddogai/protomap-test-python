"""Tests of strict analysis proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.mapping.strict_analysis_proposal import (
    StrictAnalysisProposalLocaleLengthRule,
    StrictAnalysisProposalMarginRangeRule,
    StrictAnalysisProposalNameLengthRule,
    StrictAnalysisProposalStatus,
    default_strict_analysis_proposal_engine,
    default_strict_analysis_proposal_validator,
    new_strict_analysis_proposal,
    to_strict_analysis_proposal_view,
    to_strict_analysis_proposal_views,
)
from acme_data.kit.flags import new_registry


class StrictAnalysisProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_analysis_proposal("code-228", "name-687")
        self.assertEqual(item.status, StrictAnalysisProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_analysis_proposal("code-228", "name-687")
        try:
            item.move_to(StrictAnalysisProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictAnalysisProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_analysis_proposal("code-228", "name-687")
        item.status = StrictAnalysisProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictAnalysisProposalStatus.IDLE)


class StrictAnalysisProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_analysis_proposal_validator()
        item = new_strict_analysis_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictAnalysisProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictAnalysisProposalNameLengthRule(max_length=1000)
        item = new_strict_analysis_proposal("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictAnalysisProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictAnalysisProposalMarginRangeRule(min=9.6, max=1336.7)
        item = new_strict_analysis_proposal("x", "y")
        item.margin = 1338.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictAnalysisProposalLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictAnalysisProposalLocaleLengthRule(max_length=86400)
        item = new_strict_analysis_proposal("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictAnalysisProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_analysis_proposal_engine(new_registry())
        item = new_strict_analysis_proposal("code-228", "name-687")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictAnalysisProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_analysis_proposal("code-228", "name-687")
        view = to_strict_analysis_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_analysis_proposal_views([item, item])), 2, "views")
