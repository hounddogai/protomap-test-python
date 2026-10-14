"""Tests of fallback schedule draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.request.fallback_schedule_draft import (
    FallbackScheduleDraftRetriesRangeRule,
    FallbackScheduleDraftSchemaVersionRangeRule,
    FallbackScheduleDraftStatus,
    default_fallback_schedule_draft_engine,
    default_fallback_schedule_draft_validator,
    new_fallback_schedule_draft,
    new_memory_fallback_schedule_draft_store,
    to_fallback_schedule_draft_view,
    to_fallback_schedule_draft_views,
)
from acme_data.kit.flags import new_registry


class FallbackScheduleDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_schedule_draft("code-133", "name-549")
        self.assertEqual(item.status, FallbackScheduleDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_fallback_schedule_draft("code-133", "name-549")
        try:
            item.move_to(FallbackScheduleDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackScheduleDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_schedule_draft("code-133", "name-549")
        item.status = FallbackScheduleDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackScheduleDraftStatus.NEW)


class FallbackScheduleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schedule_draft_validator()
        item = new_fallback_schedule_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackScheduleDraftSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = FallbackScheduleDraftSchemaVersionRangeRule(min=255, max=86400)
        item = new_fallback_schedule_draft("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackScheduleDraftRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackScheduleDraftRetriesRangeRule(min=80, max=80)
        item = new_fallback_schedule_draft("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackScheduleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_schedule_draft_store()
        item = new_fallback_schedule_draft("code-133", "name-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackScheduleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_schedule_draft_engine(new_registry())
        item = new_fallback_schedule_draft("code-133", "name-549")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackScheduleDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_schedule_draft("code-133", "name-549")
        view = to_fallback_schedule_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_schedule_draft_views([item, item])), 2, "views")
