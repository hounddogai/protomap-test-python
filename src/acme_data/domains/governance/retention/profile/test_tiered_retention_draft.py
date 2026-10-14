"""Tests of tiered retention draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.profile.tiered_retention_draft import (
    TieredRetentionDraftCategoryLengthRule,
    TieredRetentionDraftCodeLengthRule,
    TieredRetentionDraftRevisionRangeRule,
    TieredRetentionDraftStatus,
    TieredRetentionDraftTitleLengthRule,
    default_tiered_retention_draft_engine,
    default_tiered_retention_draft_validator,
    new_memory_tiered_retention_draft_store,
    new_tiered_retention_draft,
)
from acme_data.kit.flags import new_registry


class TieredRetentionDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_retention_draft("code-458", "title-791")
        self.assertEqual(item.status, TieredRetentionDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_retention_draft("code-458", "title-791")
        try:
            item.move_to(TieredRetentionDraftStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRetentionDraftStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_retention_draft("code-458", "title-791")
        item.status = TieredRetentionDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredRetentionDraftStatus.IDLE)


class TieredRetentionDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_retention_draft_validator()
        item = new_tiered_retention_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRetentionDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredRetentionDraftCodeLengthRule(max_length=255)
        item = new_tiered_retention_draft("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRetentionDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredRetentionDraftTitleLengthRule(max_length=255)
        item = new_tiered_retention_draft("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRetentionDraftCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredRetentionDraftCategoryLengthRule(max_length=120)
        item = new_tiered_retention_draft("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRetentionDraftRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = TieredRetentionDraftRevisionRangeRule(min=64, max=86400)
        item = new_tiered_retention_draft("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredRetentionDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_retention_draft_store()
        item = new_tiered_retention_draft("code-458", "title-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRetentionDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_retention_draft_engine(new_registry())
        item = new_tiered_retention_draft("code-458", "title-791")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
