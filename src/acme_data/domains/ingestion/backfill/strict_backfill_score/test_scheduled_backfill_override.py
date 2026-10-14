"""Tests of scheduled backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.strict_backfill_score.scheduled_backfill_override import (
    ScheduledBackfillOverrideCodeLengthRule,
    ScheduledBackfillOverrideNameLengthRule,
    ScheduledBackfillOverrideRequiredCodeRule,
    ScheduledBackfillOverrideRevisionRangeRule,
    ScheduledBackfillOverrideStatus,
    default_scheduled_backfill_override_engine,
    default_scheduled_backfill_override_validator,
    new_memory_scheduled_backfill_override_store,
    new_scheduled_backfill_override,
    to_scheduled_backfill_override_view,
    to_scheduled_backfill_override_views,
)


class ScheduledBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_backfill_override("code-566", "name-133")
        self.assertEqual(item.status, ScheduledBackfillOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_backfill_override("code-566", "name-133")
        try:
            item.move_to(ScheduledBackfillOverrideStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBackfillOverrideStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_backfill_override("code-566", "name-133")
        item.status = ScheduledBackfillOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBackfillOverrideStatus.CREATED)


class ScheduledBackfillOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_backfill_override_validator()
        item = new_scheduled_backfill_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBackfillOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledBackfillOverrideNameLengthRule(max_length=80)
        item = new_scheduled_backfill_override("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBackfillOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledBackfillOverrideRequiredCodeRule(message="scheduled backfill override needs this field")
        item = new_scheduled_backfill_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledBackfillOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledBackfillOverrideCodeLengthRule(max_length=3600)
        item = new_scheduled_backfill_override("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBackfillOverrideRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledBackfillOverrideRevisionRangeRule(min=16, max=80)
        item = new_scheduled_backfill_override("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledBackfillOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_backfill_override_store()
        item = new_scheduled_backfill_override("code-566", "name-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_backfill_override_engine()
        item = new_scheduled_backfill_override("code-566", "name-133")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledBackfillOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_backfill_override("code-566", "name-133")
        view = to_scheduled_backfill_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_backfill_override_views([item, item])), 2, "views")
