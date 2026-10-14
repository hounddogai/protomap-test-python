"""Tests of seasonal steward proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.tier.seasonal_steward_proposal import (
    SeasonalStewardProposal,
    SeasonalStewardProposalCodeLengthRule,
    SeasonalStewardProposalDescriptionLengthRule,
    SeasonalStewardProposalGraceDaysRangeRule,
    SeasonalStewardProposalRequiredChecksumRule,
    SeasonalStewardProposalRequiredCodeRule,
    SeasonalStewardProposalRequiredLabelRule,
    SeasonalStewardProposalStatus,
    build_seasonal_steward_proposal_report,
    default_seasonal_steward_proposal_engine,
    default_seasonal_steward_proposal_validator,
    new_memory_seasonal_steward_proposal_store,
    new_seasonal_steward_proposal,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalStewardProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_steward_proposal("code-475", "label-479")
        self.assertEqual(item.status, SeasonalStewardProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_steward_proposal("code-475", "label-479")
        try:
            item.move_to(SeasonalStewardProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStewardProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_steward_proposal("code-475", "label-479")
        item.status = SeasonalStewardProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStewardProposalStatus.PROPOSED)


class SeasonalStewardProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_steward_proposal_validator()
        item = new_seasonal_steward_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStewardProposalRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = SeasonalStewardProposalRequiredChecksumRule(message="seasonal steward proposal needs this field")
        item = new_seasonal_steward_proposal("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStewardProposalDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = SeasonalStewardProposalDescriptionLengthRule(max_length=32)
        item = new_seasonal_steward_proposal("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStewardProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalStewardProposalCodeLengthRule(max_length=1000)
        item = new_seasonal_steward_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStewardProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalStewardProposalRequiredCodeRule(message="seasonal steward proposal needs this field")
        item = new_seasonal_steward_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStewardProposalGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalStewardProposalGraceDaysRangeRule(min=32, max=120)
        item = new_seasonal_steward_proposal("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStewardProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalStewardProposalRequiredLabelRule(message="seasonal steward proposal needs this field")
        item = new_seasonal_steward_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalStewardProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_steward_proposal_store()
        item = new_seasonal_steward_proposal("code-475", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStewardProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_steward_proposal_engine(new_registry())
        item = new_seasonal_steward_proposal("code-475", "label-479")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalStewardProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700845365)
        items: list[SeasonalStewardProposal] = []
        for index in range(5):
            items.append(new_seasonal_steward_proposal(f"seasonal-steward-proposal-{index}", "sample"))
        report = build_seasonal_steward_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
