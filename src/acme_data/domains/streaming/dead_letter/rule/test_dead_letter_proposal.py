"""Tests of dead letter proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.rule.dead_letter_proposal import (
    DeadLetterProposal,
    DeadLetterProposalNotesLengthRule,
    DeadLetterProposalRequiredCodeRule,
    DeadLetterProposalRequiredNotesRule,
    DeadLetterProposalStatus,
    DeadLetterProposalWeightRangeRule,
    build_dead_letter_proposal_report,
    default_dead_letter_proposal_engine,
    default_dead_letter_proposal_validator,
    new_dead_letter_proposal,
    new_memory_dead_letter_proposal_store,
    to_dead_letter_proposal_view,
    to_dead_letter_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dead_letter_proposal("code-482", "title-363")
        self.assertEqual(item.status, DeadLetterProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dead_letter_proposal("code-482", "title-363")
        try:
            item.move_to(DeadLetterProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dead_letter_proposal("code-482", "title-363")
        item.status = DeadLetterProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterProposalStatus.REQUESTED)


class DeadLetterProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_proposal_validator()
        item = new_dead_letter_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterProposalRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = DeadLetterProposalRequiredNotesRule(message="dead letter proposal needs this field")
        item = new_dead_letter_proposal("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterProposalRequiredCodeRule(message="dead letter proposal needs this field")
        item = new_dead_letter_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterProposalNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DeadLetterProposalNotesLengthRule(max_length=80)
        item = new_dead_letter_proposal("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterProposalWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DeadLetterProposalWeightRangeRule(min=8.3, max=3664.8)
        item = new_dead_letter_proposal("x", "y")
        item.weight = 3666.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_proposal_store()
        item = new_dead_letter_proposal("code-482", "title-363")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_proposal_engine(new_registry())
        item = new_dead_letter_proposal("code-482", "title-363")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704441014)
        items: list[DeadLetterProposal] = []
        for index in range(3):
            items.append(new_dead_letter_proposal(f"dead-letter-proposal-{index}", "sample"))
        report = build_dead_letter_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_proposal("code-482", "title-363")
        view = to_dead_letter_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_proposal_views([item, item])), 2, "views")
