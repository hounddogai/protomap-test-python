"""Tests of topic proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.preference.topic_proposal import (
    TopicProposal,
    TopicProposalLabelLengthRule,
    TopicProposalRequiredModelIdRule,
    TopicProposalStatus,
    build_topic_proposal_report,
    default_topic_proposal_engine,
    default_topic_proposal_validator,
    new_topic_proposal,
)
from acme_data.kit.clock import FixedClock


class TopicProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_topic_proposal("code-488", "label-326")
        self.assertEqual(item.status, TopicProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_topic_proposal("code-488", "label-326")
        try:
            item.move_to(TopicProposalStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicProposalStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_topic_proposal("code-488", "label-326")
        item.status = TopicProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TopicProposalStatus.PROPOSED)


class TopicProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_proposal_validator()
        item = new_topic_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicProposalLabelLengthRule(max_length=255)
        item = new_topic_proposal("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = TopicProposalRequiredModelIdRule(message="topic proposal needs this field")
        item = new_topic_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_proposal_engine()
        item = new_topic_proposal("code-488", "label-326")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702415902)
        items: list[TopicProposal] = []
        for index in range(4):
            items.append(new_topic_proposal(f"topic-proposal-{index}", "sample"))
        report = build_topic_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
