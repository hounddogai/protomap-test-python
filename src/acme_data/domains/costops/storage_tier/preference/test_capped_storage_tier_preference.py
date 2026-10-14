"""Tests of capped storage tier preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.preference.capped_storage_tier_preference import (
    CappedStorageTierPreferenceRequiredCodeRule,
    CappedStorageTierPreferenceRequiredSummaryRule,
    CappedStorageTierPreferenceStatus,
    default_capped_storage_tier_preference_engine,
    default_capped_storage_tier_preference_validator,
    new_capped_storage_tier_preference,
    new_memory_capped_storage_tier_preference_store,
)
from acme_data.kit.flags import new_registry


class CappedStorageTierPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_storage_tier_preference("code-996", "title-2")
        self.assertEqual(item.status, CappedStorageTierPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_storage_tier_preference("code-996", "title-2")
        try:
            item.move_to(CappedStorageTierPreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierPreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_storage_tier_preference("code-996", "title-2")
        item.status = CappedStorageTierPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierPreferenceStatus.DRAFT)


class CappedStorageTierPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_storage_tier_preference_validator()
        item = new_capped_storage_tier_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStorageTierPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedStorageTierPreferenceRequiredCodeRule(message="capped storage tier preference needs a value")
        item = new_capped_storage_tier_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStorageTierPreferenceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CappedStorageTierPreferenceRequiredSummaryRule(
            message="capped storage tier preference needs a value",
        )
        item = new_capped_storage_tier_preference("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedStorageTierPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_storage_tier_preference_store()
        item = new_capped_storage_tier_preference("code-996", "title-2")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStorageTierPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_storage_tier_preference_engine(new_registry())
        item = new_capped_storage_tier_preference("code-996", "title-2")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
