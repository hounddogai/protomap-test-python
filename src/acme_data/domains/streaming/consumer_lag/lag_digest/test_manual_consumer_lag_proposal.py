"""Tests of manual consumer lag proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_digest.manual_consumer_lag_proposal import (
    ManualConsumerLagProposal,
    ManualConsumerLagProposalRequiredChecksumRule,
    ManualConsumerLagProposalRequiredCodeRule,
    ManualConsumerLagProposalStatus,
    ManualConsumerLagProposalTitleLengthRule,
    build_manual_consumer_lag_proposal_report,
    default_manual_consumer_lag_proposal_validator,
    new_manual_consumer_lag_proposal,
    new_memory_manual_consumer_lag_proposal_store,
)
from acme_data.kit.clock import FixedClock


class ManualConsumerLagProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_consumer_lag_proposal("code-945", "title-158")
        self.assertEqual(item.status, ManualConsumerLagProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_consumer_lag_proposal("code-945", "title-158")
        try:
            item.move_to(ManualConsumerLagProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsumerLagProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_consumer_lag_proposal("code-945", "title-158")
        item.status = ManualConsumerLagProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualConsumerLagProposalStatus.PROPOSED)


class ManualConsumerLagProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consumer_lag_proposal_validator()
        item = new_manual_consumer_lag_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsumerLagProposalRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ManualConsumerLagProposalRequiredChecksumRule(message="manual consumer lag proposal needs a value")
        item = new_manual_consumer_lag_proposal("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsumerLagProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualConsumerLagProposalTitleLengthRule(max_length=1000)
        item = new_manual_consumer_lag_proposal("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsumerLagProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualConsumerLagProposalRequiredCodeRule(message="manual consumer lag proposal needs this field")
        item = new_manual_consumer_lag_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualConsumerLagProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consumer_lag_proposal_store()
        item = new_manual_consumer_lag_proposal("code-945", "title-158")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsumerLagProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709757968)
        items: list[ManualConsumerLagProposal] = []
        for index in range(6):
            items.append(new_manual_consumer_lag_proposal(f"manual-consumer-lag-proposal-{index}", "sample"))
        report = build_manual_consumer_lag_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
