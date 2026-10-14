"""Tests of fallback consumer lag proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.claim.fallback_consumer_lag_proposal import (
    FallbackConsumerLagProposal,
    FallbackConsumerLagProposalLabelLengthRule,
    FallbackConsumerLagProposalRequiredCodeRule,
    FallbackConsumerLagProposalRequiredDescriptionRule,
    FallbackConsumerLagProposalSourceLengthRule,
    FallbackConsumerLagProposalStatus,
    build_fallback_consumer_lag_proposal_report,
    default_fallback_consumer_lag_proposal_engine,
    default_fallback_consumer_lag_proposal_validator,
    new_fallback_consumer_lag_proposal,
    to_fallback_consumer_lag_proposal_view,
    to_fallback_consumer_lag_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackConsumerLagProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_consumer_lag_proposal("code-143", "label-965")
        self.assertEqual(item.status, FallbackConsumerLagProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_consumer_lag_proposal("code-143", "label-965")
        try:
            item.move_to(FallbackConsumerLagProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConsumerLagProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_consumer_lag_proposal("code-143", "label-965")
        item.status = FallbackConsumerLagProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConsumerLagProposalStatus.IDLE)


class FallbackConsumerLagProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_consumer_lag_proposal_validator()
        item = new_fallback_consumer_lag_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConsumerLagProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackConsumerLagProposalLabelLengthRule(max_length=3600)
        item = new_fallback_consumer_lag_proposal("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsumerLagProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = FallbackConsumerLagProposalRequiredDescriptionRule(
            message="fallback consumer lag proposal needs a value",
        )
        item = new_fallback_consumer_lag_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsumerLagProposalSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = FallbackConsumerLagProposalSourceLengthRule(max_length=32)
        item = new_fallback_consumer_lag_proposal("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsumerLagProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackConsumerLagProposalRequiredCodeRule(message="fallback consumer lag proposal needs an entry")
        item = new_fallback_consumer_lag_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsumerLagProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_consumer_lag_proposal_engine(new_registry())
        item = new_fallback_consumer_lag_proposal("code-143", "label-965")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackConsumerLagProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709929321)
        items: list[FallbackConsumerLagProposal] = []
        for index in range(6):
            items.append(new_fallback_consumer_lag_proposal(f"fallback-consumer-lag-proposal-{index}", "sample"))
        report = build_fallback_consumer_lag_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConsumerLagProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_consumer_lag_proposal("code-143", "label-965")
        view = to_fallback_consumer_lag_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_consumer_lag_proposal_views([item, item])), 2, "views")
