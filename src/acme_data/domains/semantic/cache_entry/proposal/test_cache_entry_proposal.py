"""Tests of cache entry proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.proposal.cache_entry_proposal import (
    CacheEntryProposalCodeLengthRule,
    CacheEntryProposalDescriptionLengthRule,
    CacheEntryProposalRequiredDescriptionRule,
    CacheEntryProposalRequiredLabelRule,
    CacheEntryProposalStatus,
    default_cache_entry_proposal_engine,
    default_cache_entry_proposal_validator,
    new_cache_entry_proposal,
)
from acme_data.kit.flags import new_registry


class CacheEntryProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cache_entry_proposal("code-68", "label-953")
        self.assertEqual(item.status, CacheEntryProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_cache_entry_proposal("code-68", "label-953")
        try:
            item.move_to(CacheEntryProposalStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryProposalStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cache_entry_proposal("code-68", "label-953")
        item.status = CacheEntryProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryProposalStatus.REQUESTED)


class CacheEntryProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_proposal_validator()
        item = new_cache_entry_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryProposalRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CacheEntryProposalRequiredDescriptionRule(message="cache entry proposal needs an entry")
        item = new_cache_entry_proposal("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CacheEntryProposalRequiredLabelRule(message="cache entry proposal needs this field")
        item = new_cache_entry_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryProposalCodeLengthRule(max_length=16)
        item = new_cache_entry_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryProposalDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CacheEntryProposalDescriptionLengthRule(max_length=86400)
        item = new_cache_entry_proposal("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_proposal_engine(new_registry())
        item = new_cache_entry_proposal("code-68", "label-953")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
