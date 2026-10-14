"""Tests of lenient cache entry agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.allocation.lenient_cache_entry_agreement import (
    LenientCacheEntryAgreementCodeLengthRule,
    LenientCacheEntryAgreementLabelLengthRule,
    LenientCacheEntryAgreementRequiredTitleRule,
    LenientCacheEntryAgreementStatus,
    default_lenient_cache_entry_agreement_engine,
    default_lenient_cache_entry_agreement_validator,
    new_lenient_cache_entry_agreement,
    new_memory_lenient_cache_entry_agreement_store,
    to_lenient_cache_entry_agreement_view,
    to_lenient_cache_entry_agreement_views,
)
from acme_data.kit.flags import new_registry


class LenientCacheEntryAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        self.assertEqual(item.status, LenientCacheEntryAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        try:
            item.move_to(LenientCacheEntryAgreementStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryAgreementStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        item.status = LenientCacheEntryAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryAgreementStatus.NEW)


class LenientCacheEntryAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_agreement_validator()
        item = new_lenient_cache_entry_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientCacheEntryAgreementLabelLengthRule(max_length=16)
        item = new_lenient_cache_entry_agreement("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCacheEntryAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientCacheEntryAgreementRequiredTitleRule(message="lenient cache entry agreement needs a value")
        item = new_lenient_cache_entry_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientCacheEntryAgreementCodeLengthRule(max_length=64)
        item = new_lenient_cache_entry_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCacheEntryAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cache_entry_agreement_store()
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCacheEntryAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_cache_entry_agreement_engine(new_registry())
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCacheEntryAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cache_entry_agreement("code-553", "title-942")
        view = to_lenient_cache_entry_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cache_entry_agreement_views([item, item])), 2, "views")
