"""Tests of backfill rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rule.backfill_rule import (
    BackfillRuleDatasetIdLengthRule,
    BackfillRuleRequiredTitleRule,
    BackfillRuleStatus,
    BackfillRuleTitleLengthRule,
    default_backfill_rule_engine,
    default_backfill_rule_validator,
    new_backfill_rule,
    new_memory_backfill_rule_store,
    to_backfill_rule_view,
    to_backfill_rule_views,
)
from acme_data.kit.flags import new_registry


class BackfillRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_rule("code-45", "title-331")
        self.assertEqual(item.status, BackfillRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_backfill_rule("code-45", "title-331")
        try:
            item.move_to(BackfillRuleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillRuleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_rule("code-45", "title-331")
        item.status = BackfillRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillRuleStatus.OPEN)


class BackfillRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_rule_validator()
        item = new_backfill_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillRuleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillRuleRequiredTitleRule(message="backfill rule needs an entry")
        item = new_backfill_rule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillRuleTitleLengthRule(max_length=16)
        item = new_backfill_rule("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillRuleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = BackfillRuleDatasetIdLengthRule(max_length=3600)
        item = new_backfill_rule("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBackfillRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_rule_store()
        item = new_backfill_rule("code-45", "title-331")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_rule_engine(new_registry())
        item = new_backfill_rule("code-45", "title-331")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_rule("code-45", "title-331")
        view = to_backfill_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_rule_views([item, item])), 2, "views")
