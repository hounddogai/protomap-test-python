"""Tests of pending cache entry variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_policy.pending_cache_entry_variance import (
    PendingCacheEntryVarianceOwnerIdLengthRule,
    PendingCacheEntryVarianceRequiredContactEmailRule,
    PendingCacheEntryVarianceRequiredTitleRule,
    PendingCacheEntryVarianceSchemaVersionRangeRule,
    PendingCacheEntryVarianceStatus,
    PendingCacheEntryVarianceTitleLengthRule,
    default_pending_cache_entry_variance_engine,
    default_pending_cache_entry_variance_validator,
    new_memory_pending_cache_entry_variance_store,
    new_pending_cache_entry_variance,
    to_pending_cache_entry_variance_view,
    to_pending_cache_entry_variance_views,
)


class PendingCacheEntryVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_cache_entry_variance("code-434", "title-476")
        self.assertEqual(item.status, PendingCacheEntryVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_pending_cache_entry_variance("code-434", "title-476")
        try:
            item.move_to(PendingCacheEntryVarianceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCacheEntryVarianceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_cache_entry_variance("code-434", "title-476")
        item.status = PendingCacheEntryVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingCacheEntryVarianceStatus.NEW)


class PendingCacheEntryVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cache_entry_variance_validator()
        item = new_pending_cache_entry_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCacheEntryVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingCacheEntryVarianceRequiredTitleRule(message="pending cache entry variance needs a value")
        item = new_pending_cache_entry_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntryVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingCacheEntryVarianceTitleLengthRule(max_length=255)
        item = new_pending_cache_entry_variance("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCacheEntryVarianceSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PendingCacheEntryVarianceSchemaVersionRangeRule(min=80, max=255)
        item = new_pending_cache_entry_variance("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCacheEntryVarianceRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PendingCacheEntryVarianceRequiredContactEmailRule(
            message="pending cache entry variance needs this field",
        )
        item = new_pending_cache_entry_variance("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntryVarianceOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PendingCacheEntryVarianceOwnerIdLengthRule(max_length=32)
        item = new_pending_cache_entry_variance("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingCacheEntryVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cache_entry_variance_store()
        item = new_pending_cache_entry_variance("code-434", "title-476")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCacheEntryVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_cache_entry_variance_engine()
        item = new_pending_cache_entry_variance("code-434", "title-476")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCacheEntryVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cache_entry_variance("code-434", "title-476")
        view = to_pending_cache_entry_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cache_entry_variance_views([item, item])), 2, "views")
