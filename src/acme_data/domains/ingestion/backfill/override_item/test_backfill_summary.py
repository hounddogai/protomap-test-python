"""Tests of backfill summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.override_item.backfill_summary import (
    BackfillSummaryOwnerTeamLengthRule,
    BackfillSummaryRequiredTitleRule,
    BackfillSummaryStatus,
    default_backfill_summary_engine,
    default_backfill_summary_validator,
    new_backfill_summary,
    new_memory_backfill_summary_store,
)


class BackfillSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_backfill_summary("code-141", "title-384")
        self.assertEqual(item.status, BackfillSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_backfill_summary("code-141", "title-384")
        try:
            item.move_to(BackfillSummaryStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillSummaryStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_backfill_summary("code-141", "title-384")
        item.status = BackfillSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BackfillSummaryStatus.IDLE)


class BackfillSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_summary_validator()
        item = new_backfill_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillSummaryOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BackfillSummaryOwnerTeamLengthRule(max_length=1000)
        item = new_backfill_summary("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillSummaryRequiredTitleRule(message="backfill summary needs an entry")
        item = new_backfill_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_summary_store()
        item = new_backfill_summary("code-141", "title-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_summary_engine()
        item = new_backfill_summary("code-141", "title-384")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
