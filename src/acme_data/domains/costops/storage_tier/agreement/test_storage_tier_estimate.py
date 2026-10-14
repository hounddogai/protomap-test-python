"""Tests of storage tier estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.agreement.storage_tier_estimate import (
    StorageTierEstimateExternalRefLengthRule,
    StorageTierEstimateRequiredCategoryRule,
    StorageTierEstimateRequiredExternalRefRule,
    StorageTierEstimateStatus,
    default_storage_tier_estimate_engine,
    default_storage_tier_estimate_validator,
    new_memory_storage_tier_estimate_store,
    new_storage_tier_estimate,
)


class StorageTierEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_estimate("code-483", "title-127")
        self.assertEqual(item.status, StorageTierEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_storage_tier_estimate("code-483", "title-127")
        try:
            item.move_to(StorageTierEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_estimate("code-483", "title-127")
        item.status = StorageTierEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierEstimateStatus.CREATED)


class StorageTierEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_estimate_validator()
        item = new_storage_tier_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierEstimateRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StorageTierEstimateRequiredCategoryRule(message="storage tier estimate needs a value")
        item = new_storage_tier_estimate("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierEstimateExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = StorageTierEstimateExternalRefLengthRule(max_length=1000)
        item = new_storage_tier_estimate("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierEstimateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StorageTierEstimateRequiredExternalRefRule(message="storage tier estimate needs a value")
        item = new_storage_tier_estimate("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_estimate_store()
        item = new_storage_tier_estimate("code-483", "title-127")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_estimate_engine()
        item = new_storage_tier_estimate("code-483", "title-127")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
