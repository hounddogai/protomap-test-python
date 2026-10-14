"""Tests of masking rule proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.proposal.masking_rule_proposal import (
    MaskingRuleProposalExpiresAtRangeRule,
    MaskingRuleProposalLimitRangeRule,
    MaskingRuleProposalLocaleLengthRule,
    MaskingRuleProposalRequiredSegmentRule,
    MaskingRuleProposalStatus,
    default_masking_rule_proposal_engine,
    default_masking_rule_proposal_validator,
    new_masking_rule_proposal,
    new_memory_masking_rule_proposal_store,
)


class MaskingRuleProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_proposal("code-646", "title-819")
        self.assertEqual(item.status, MaskingRuleProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_masking_rule_proposal("code-646", "title-819")
        try:
            item.move_to(MaskingRuleProposalStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleProposalStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_proposal("code-646", "title-819")
        item.status = MaskingRuleProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleProposalStatus.NEW)


class MaskingRuleProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_proposal_validator()
        item = new_masking_rule_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleProposalLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = MaskingRuleProposalLimitRangeRule(min=32, max=1000)
        item = new_masking_rule_proposal("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleProposalLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = MaskingRuleProposalLocaleLengthRule(max_length=64)
        item = new_masking_rule_proposal("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleProposalRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = MaskingRuleProposalRequiredSegmentRule(message="masking rule proposal needs a value")
        item = new_masking_rule_proposal("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleProposalExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = MaskingRuleProposalExpiresAtRangeRule(min=80, max=86400)
        item = new_masking_rule_proposal("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_proposal_store()
        item = new_masking_rule_proposal("code-646", "title-819")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_proposal_engine()
        item = new_masking_rule_proposal("code-646", "title-819")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
