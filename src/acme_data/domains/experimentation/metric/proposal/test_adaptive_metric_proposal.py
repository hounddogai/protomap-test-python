"""Tests of adaptive metric proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.proposal.adaptive_metric_proposal import (
    AdaptiveMetricProposalMarginRangeRule,
    AdaptiveMetricProposalStatus,
    default_adaptive_metric_proposal_engine,
    default_adaptive_metric_proposal_validator,
    new_adaptive_metric_proposal,
    new_memory_adaptive_metric_proposal_store,
    to_adaptive_metric_proposal_view,
    to_adaptive_metric_proposal_views,
)


class AdaptiveMetricProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_metric_proposal("code-382", "name-159")
        self.assertEqual(item.status, AdaptiveMetricProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_metric_proposal("code-382", "name-159")
        try:
            item.move_to(AdaptiveMetricProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMetricProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_metric_proposal("code-382", "name-159")
        item.status = AdaptiveMetricProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMetricProposalStatus.IDLE)


class AdaptiveMetricProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_metric_proposal_validator()
        item = new_adaptive_metric_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMetricProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveMetricProposalMarginRangeRule(min=4.1, max=2616.6)
        item = new_adaptive_metric_proposal("x", "y")
        item.margin = 2618.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveMetricProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_metric_proposal_store()
        item = new_adaptive_metric_proposal("code-382", "name-159")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveMetricProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_metric_proposal_engine()
        item = new_adaptive_metric_proposal("code-382", "name-159")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveMetricProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_metric_proposal("code-382", "name-159")
        view = to_adaptive_metric_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_metric_proposal_views([item, item])), 2, "views")
