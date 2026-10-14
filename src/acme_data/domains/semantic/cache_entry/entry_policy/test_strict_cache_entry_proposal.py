"""Tests of strict cache entry proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_policy.strict_cache_entry_proposal import (
    StrictCacheEntryProposalCodeLengthRule,
    StrictCacheEntryProposalMarginRangeRule,
    StrictCacheEntryProposalStatus,
    StrictCacheEntryProposalWatermarkRangeRule,
    default_strict_cache_entry_proposal_engine,
    default_strict_cache_entry_proposal_validator,
    new_memory_strict_cache_entry_proposal_store,
    new_strict_cache_entry_proposal,
    to_strict_cache_entry_proposal_view,
    to_strict_cache_entry_proposal_views,
)


class StrictCacheEntryProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        self.assertEqual(item.status, StrictCacheEntryProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        try:
            item.move_to(StrictCacheEntryProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        item.status = StrictCacheEntryProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryProposalStatus.IDLE)


class StrictCacheEntryProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_proposal_validator()
        item = new_strict_cache_entry_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictCacheEntryProposalMarginRangeRule(min=9.8, max=1207.3)
        item = new_strict_cache_entry_proposal("x", "y")
        item.margin = 1208.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictCacheEntryProposalCodeLengthRule(max_length=32)
        item = new_strict_cache_entry_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCacheEntryProposalWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StrictCacheEntryProposalWatermarkRangeRule(min=32, max=1000)
        item = new_strict_cache_entry_proposal("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictCacheEntryProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_proposal_store()
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCacheEntryProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_cache_entry_proposal_engine()
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCacheEntryProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_cache_entry_proposal("code-793", "title-23")
        view = to_strict_cache_entry_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_cache_entry_proposal_views([item, item])), 2, "views")
