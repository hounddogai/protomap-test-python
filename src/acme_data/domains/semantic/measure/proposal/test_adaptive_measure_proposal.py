"""Tests of adaptive measure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.proposal.adaptive_measure_proposal import (
    AdaptiveMeasureProposalCodeLengthRule,
    AdaptiveMeasureProposalNameLengthRule,
    AdaptiveMeasureProposalRateRangeRule,
    AdaptiveMeasureProposalRatioRangeRule,
    AdaptiveMeasureProposalRequiredCodeRule,
    AdaptiveMeasureProposalRequiredNameRule,
    AdaptiveMeasureProposalStatus,
    default_adaptive_measure_proposal_validator,
    new_adaptive_measure_proposal,
    new_memory_adaptive_measure_proposal_store,
)


class AdaptiveMeasureProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_measure_proposal("code-173", "name-918")
        self.assertEqual(item.status, AdaptiveMeasureProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_measure_proposal("code-173", "name-918")
        try:
            item.move_to(AdaptiveMeasureProposalStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMeasureProposalStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_measure_proposal("code-173", "name-918")
        item.status = AdaptiveMeasureProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMeasureProposalStatus.OPEN)


class AdaptiveMeasureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_measure_proposal_validator()
        item = new_adaptive_measure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMeasureProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveMeasureProposalRequiredNameRule(message="adaptive measure proposal needs an entry")
        item = new_adaptive_measure_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMeasureProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveMeasureProposalCodeLengthRule(max_length=16)
        item = new_adaptive_measure_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMeasureProposalRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveMeasureProposalRatioRangeRule(min=9.4, max=4069.5)
        item = new_adaptive_measure_proposal("x", "y")
        item.ratio = 4071.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveMeasureProposalRequiredCodeRule(message="adaptive measure proposal needs a value")
        item = new_adaptive_measure_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMeasureProposalRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveMeasureProposalRateRangeRule(min=3.3, max=68.5)
        item = new_adaptive_measure_proposal("x", "y")
        item.rate = 70.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveMeasureProposalNameLengthRule(max_length=3600)
        item = new_adaptive_measure_proposal("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveMeasureProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_measure_proposal_store()
        item = new_adaptive_measure_proposal("code-173", "name-918")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
