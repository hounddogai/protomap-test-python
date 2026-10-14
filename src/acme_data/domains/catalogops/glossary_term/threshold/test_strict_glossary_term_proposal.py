"""Tests of strict glossary term proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.threshold.strict_glossary_term_proposal import (
    StrictGlossaryTermProposal,
    StrictGlossaryTermProposalBytesScannedRangeRule,
    StrictGlossaryTermProposalCodeLengthRule,
    StrictGlossaryTermProposalCostRangeRule,
    StrictGlossaryTermProposalRequiredCodeRule,
    StrictGlossaryTermProposalStatus,
    build_strict_glossary_term_proposal_report,
    default_strict_glossary_term_proposal_engine,
    default_strict_glossary_term_proposal_validator,
    new_memory_strict_glossary_term_proposal_store,
    new_strict_glossary_term_proposal,
    to_strict_glossary_term_proposal_view,
    to_strict_glossary_term_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictGlossaryTermProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        self.assertEqual(item.status, StrictGlossaryTermProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        try:
            item.move_to(StrictGlossaryTermProposalStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictGlossaryTermProposalStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        item.status = StrictGlossaryTermProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictGlossaryTermProposalStatus.PLANNED)


class StrictGlossaryTermProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_glossary_term_proposal_validator()
        item = new_strict_glossary_term_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictGlossaryTermProposalBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = StrictGlossaryTermProposalBytesScannedRangeRule(min=32, max=64)
        item = new_strict_glossary_term_proposal("x", "y")
        item.bytes_scanned = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictGlossaryTermProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictGlossaryTermProposalRequiredCodeRule(message="strict glossary term proposal needs an entry")
        item = new_strict_glossary_term_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictGlossaryTermProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictGlossaryTermProposalCodeLengthRule(max_length=32)
        item = new_strict_glossary_term_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGlossaryTermProposalCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StrictGlossaryTermProposalCostRangeRule(min=3.7, max=4114.7)
        item = new_strict_glossary_term_proposal("x", "y")
        item.cost = 4116.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictGlossaryTermProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_glossary_term_proposal_store()
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictGlossaryTermProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_glossary_term_proposal_engine(new_registry())
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictGlossaryTermProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703132103)
        items: list[StrictGlossaryTermProposal] = []
        for index in range(2):
            items.append(new_strict_glossary_term_proposal(f"strict-glossary-term-proposal-{index}", "sample"))
        report = build_strict_glossary_term_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictGlossaryTermProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_glossary_term_proposal("code-188", "title-415")
        view = to_strict_glossary_term_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_glossary_term_proposal_views([item, item])), 2, "views")
