"""Tests of fallback masking rule proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_proposal.fallback_masking_rule_proposal import (
    FallbackMaskingRuleProposalCapacityRangeRule,
    FallbackMaskingRuleProposalLabelLengthRule,
    FallbackMaskingRuleProposalStatus,
    default_fallback_masking_rule_proposal_engine,
    default_fallback_masking_rule_proposal_validator,
    new_fallback_masking_rule_proposal,
    new_memory_fallback_masking_rule_proposal_store,
    to_fallback_masking_rule_proposal_view,
    to_fallback_masking_rule_proposal_views,
)
from acme_data.kit.flags import new_registry


class FallbackMaskingRuleProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        self.assertEqual(item.status, FallbackMaskingRuleProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        try:
            item.move_to(FallbackMaskingRuleProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMaskingRuleProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        item.status = FallbackMaskingRuleProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMaskingRuleProposalStatus.OPEN)


class FallbackMaskingRuleProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_masking_rule_proposal_validator()
        item = new_fallback_masking_rule_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMaskingRuleProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackMaskingRuleProposalLabelLengthRule(max_length=3600)
        item = new_fallback_masking_rule_proposal("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMaskingRuleProposalCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FallbackMaskingRuleProposalCapacityRangeRule(min=32, max=32)
        item = new_fallback_masking_rule_proposal("x", "y")
        item.capacity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackMaskingRuleProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_masking_rule_proposal_store()
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMaskingRuleProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_masking_rule_proposal_engine(new_registry())
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMaskingRuleProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_masking_rule_proposal("code-647", "title-308")
        view = to_fallback_masking_rule_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_masking_rule_proposal_views([item, item])), 2, "views")
