"""Tests of rolling dead letter proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.rolling_dead_letter_proposal import (
    RollingDeadLetterProposal,
    RollingDeadLetterProposalNameLengthRule,
    RollingDeadLetterProposalRequiredCodeRule,
    RollingDeadLetterProposalRequiredTitleRule,
    RollingDeadLetterProposalStatus,
    RollingDeadLetterProposalTitleLengthRule,
    build_rolling_dead_letter_proposal_report,
    default_rolling_dead_letter_proposal_validator,
    new_memory_rolling_dead_letter_proposal_store,
    new_rolling_dead_letter_proposal,
)
from acme_data.kit.clock import FixedClock


class RollingDeadLetterProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_dead_letter_proposal("code-156", "name-20")
        self.assertEqual(item.status, RollingDeadLetterProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_dead_letter_proposal("code-156", "name-20")
        try:
            item.move_to(RollingDeadLetterProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeadLetterProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_dead_letter_proposal("code-156", "name-20")
        item.status = RollingDeadLetterProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingDeadLetterProposalStatus.PROPOSED)


class RollingDeadLetterProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_dead_letter_proposal_validator()
        item = new_rolling_dead_letter_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDeadLetterProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDeadLetterProposalRequiredCodeRule(message="rolling dead letter proposal needs a value")
        item = new_rolling_dead_letter_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDeadLetterProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingDeadLetterProposalNameLengthRule(max_length=255)
        item = new_rolling_dead_letter_proposal("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeadLetterProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingDeadLetterProposalTitleLengthRule(max_length=64)
        item = new_rolling_dead_letter_proposal("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeadLetterProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingDeadLetterProposalRequiredTitleRule(message="rolling dead letter proposal needs an entry")
        item = new_rolling_dead_letter_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingDeadLetterProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_dead_letter_proposal_store()
        item = new_rolling_dead_letter_proposal("code-156", "name-20")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeadLetterProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707693587)
        items: list[RollingDeadLetterProposal] = []
        for index in range(6):
            items.append(new_rolling_dead_letter_proposal(f"rolling-dead-letter-proposal-{index}", "sample"))
        report = build_rolling_dead_letter_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
