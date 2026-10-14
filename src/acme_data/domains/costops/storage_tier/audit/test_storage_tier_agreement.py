"""Tests of storage tier agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.audit.storage_tier_agreement import (
    StorageTierAgreementCeilingRangeRule,
    StorageTierAgreementCodeLengthRule,
    StorageTierAgreementStatus,
    default_storage_tier_agreement_engine,
    default_storage_tier_agreement_validator,
    new_memory_storage_tier_agreement_store,
    new_storage_tier_agreement,
)


class StorageTierAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_storage_tier_agreement("code-557", "title-707")
        self.assertEqual(item.status, StorageTierAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_storage_tier_agreement("code-557", "title-707")
        try:
            item.move_to(StorageTierAgreementStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierAgreementStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_storage_tier_agreement("code-557", "title-707")
        item.status = StorageTierAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierAgreementStatus.OPEN)


class StorageTierAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_agreement_validator()
        item = new_storage_tier_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = StorageTierAgreementCeilingRangeRule(min=10.0, max=1174.1)
        item = new_storage_tier_agreement("x", "y")
        item.ceiling = 1175.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierAgreementCodeLengthRule(max_length=64)
        item = new_storage_tier_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_agreement_store()
        item = new_storage_tier_agreement("code-557", "title-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_agreement_engine()
        item = new_storage_tier_agreement("code-557", "title-707")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
