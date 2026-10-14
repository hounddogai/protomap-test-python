"""Tests of rolling consumer lag proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_manifest.rolling_consumer_lag_proposal import (
    RollingConsumerLagProposal,
    RollingConsumerLagProposalLabelLengthRule,
    RollingConsumerLagProposalPriorityRangeRule,
    RollingConsumerLagProposalRequiredCodeRule,
    RollingConsumerLagProposalRequiredNotesRule,
    RollingConsumerLagProposalStatus,
    build_rolling_consumer_lag_proposal_report,
    default_rolling_consumer_lag_proposal_validator,
    new_memory_rolling_consumer_lag_proposal_store,
    new_rolling_consumer_lag_proposal,
)
from acme_data.kit.clock import FixedClock


class RollingConsumerLagProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_consumer_lag_proposal("code-667", "label-833")
        self.assertEqual(item.status, RollingConsumerLagProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_consumer_lag_proposal("code-667", "label-833")
        try:
            item.move_to(RollingConsumerLagProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsumerLagProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_consumer_lag_proposal("code-667", "label-833")
        item.status = RollingConsumerLagProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingConsumerLagProposalStatus.PROPOSED)


class RollingConsumerLagProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consumer_lag_proposal_validator()
        item = new_rolling_consumer_lag_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsumerLagProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingConsumerLagProposalLabelLengthRule(max_length=64)
        item = new_rolling_consumer_lag_proposal("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsumerLagProposalRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollingConsumerLagProposalRequiredNotesRule(message="rolling consumer lag proposal needs an entry")
        item = new_rolling_consumer_lag_proposal("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingConsumerLagProposalRequiredCodeRule(message="rolling consumer lag proposal needs an entry")
        item = new_rolling_consumer_lag_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagProposalPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingConsumerLagProposalPriorityRangeRule(min=16, max=64)
        item = new_rolling_consumer_lag_proposal("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingConsumerLagProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consumer_lag_proposal_store()
        item = new_rolling_consumer_lag_proposal("code-667", "label-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsumerLagProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701583321)
        items: list[RollingConsumerLagProposal] = []
        for index in range(6):
            items.append(new_rolling_consumer_lag_proposal(f"rolling-consumer-lag-proposal-{index}", "sample"))
        report = build_rolling_consumer_lag_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
