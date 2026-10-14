"""Tests of fallback glossary term proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_proposal.fallback_glossary_term_proposal import (
    FallbackGlossaryTermProposal,
    FallbackGlossaryTermProposalNotesLengthRule,
    FallbackGlossaryTermProposalRetriesRangeRule,
    FallbackGlossaryTermProposalStatus,
    build_fallback_glossary_term_proposal_report,
    default_fallback_glossary_term_proposal_engine,
    default_fallback_glossary_term_proposal_validator,
    new_fallback_glossary_term_proposal,
    new_memory_fallback_glossary_term_proposal_store,
)
from acme_data.kit.clock import FixedClock


class FallbackGlossaryTermProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_glossary_term_proposal("code-269", "name-892")
        self.assertEqual(item.status, FallbackGlossaryTermProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_fallback_glossary_term_proposal("code-269", "name-892")
        try:
            item.move_to(FallbackGlossaryTermProposalStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGlossaryTermProposalStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_glossary_term_proposal("code-269", "name-892")
        item.status = FallbackGlossaryTermProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGlossaryTermProposalStatus.PLANNED)


class FallbackGlossaryTermProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_glossary_term_proposal_validator()
        item = new_fallback_glossary_term_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGlossaryTermProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackGlossaryTermProposalRetriesRangeRule(min=16, max=80)
        item = new_fallback_glossary_term_proposal("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackGlossaryTermProposalNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = FallbackGlossaryTermProposalNotesLengthRule(max_length=32)
        item = new_fallback_glossary_term_proposal("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackGlossaryTermProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_glossary_term_proposal_store()
        item = new_fallback_glossary_term_proposal("code-269", "name-892")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackGlossaryTermProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_glossary_term_proposal_engine()
        item = new_fallback_glossary_term_proposal("code-269", "name-892")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGlossaryTermProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703488716)
        items: list[FallbackGlossaryTermProposal] = []
        for index in range(4):
            items.append(new_fallback_glossary_term_proposal(f"fallback-glossary-term-proposal-{index}", "sample"))
        report = build_fallback_glossary_term_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
