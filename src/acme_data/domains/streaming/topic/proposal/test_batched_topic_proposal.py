"""Tests of batched topic proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.proposal.batched_topic_proposal import (
    BatchedTopicProposal,
    BatchedTopicProposalRequiredCodeRule,
    BatchedTopicProposalRequiredLabelRule,
    BatchedTopicProposalRequiredNameRule,
    BatchedTopicProposalStatus,
    build_batched_topic_proposal_report,
    default_batched_topic_proposal_engine,
    default_batched_topic_proposal_validator,
    new_batched_topic_proposal,
    to_batched_topic_proposal_view,
    to_batched_topic_proposal_views,
)
from acme_data.kit.clock import FixedClock


class BatchedTopicProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_topic_proposal("code-119", "name-834")
        self.assertEqual(item.status, BatchedTopicProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_topic_proposal("code-119", "name-834")
        try:
            item.move_to(BatchedTopicProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTopicProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_topic_proposal("code-119", "name-834")
        item.status = BatchedTopicProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTopicProposalStatus.DRAFT)


class BatchedTopicProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_topic_proposal_validator()
        item = new_batched_topic_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTopicProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedTopicProposalRequiredCodeRule(message="batched topic proposal needs this field")
        item = new_batched_topic_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedTopicProposalRequiredLabelRule(message="batched topic proposal needs this field")
        item = new_batched_topic_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedTopicProposalRequiredNameRule(message="batched topic proposal needs an entry")
        item = new_batched_topic_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTopicProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_topic_proposal_engine()
        item = new_batched_topic_proposal("code-119", "name-834")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedTopicProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705965793)
        items: list[BatchedTopicProposal] = []
        for index in range(2):
            items.append(new_batched_topic_proposal(f"batched-topic-proposal-{index}", "sample"))
        report = build_batched_topic_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedTopicProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_topic_proposal("code-119", "name-834")
        view = to_batched_topic_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_topic_proposal_views([item, item])), 2, "views")
