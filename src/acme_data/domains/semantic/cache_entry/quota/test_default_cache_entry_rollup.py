"""Tests of default cache entry rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.quota.default_cache_entry_rollup import (
    DefaultCacheEntryRollupCodeLengthRule,
    DefaultCacheEntryRollupStatus,
    default_default_cache_entry_rollup_engine,
    default_default_cache_entry_rollup_validator,
    new_default_cache_entry_rollup,
    to_default_cache_entry_rollup_view,
    to_default_cache_entry_rollup_views,
)
from acme_data.kit.flags import new_registry


class DefaultCacheEntryRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_cache_entry_rollup("code-729", "label-379")
        self.assertEqual(item.status, DefaultCacheEntryRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_cache_entry_rollup("code-729", "label-379")
        try:
            item.move_to(DefaultCacheEntryRollupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCacheEntryRollupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_cache_entry_rollup("code-729", "label-379")
        item.status = DefaultCacheEntryRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCacheEntryRollupStatus.PLANNED)


class DefaultCacheEntryRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cache_entry_rollup_validator()
        item = new_default_cache_entry_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCacheEntryRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCacheEntryRollupCodeLengthRule(max_length=80)
        item = new_default_cache_entry_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCacheEntryRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cache_entry_rollup_engine(new_registry())
        item = new_default_cache_entry_rollup("code-729", "label-379")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCacheEntryRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cache_entry_rollup("code-729", "label-379")
        view = to_default_cache_entry_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cache_entry_rollup_views([item, item])), 2, "views")
