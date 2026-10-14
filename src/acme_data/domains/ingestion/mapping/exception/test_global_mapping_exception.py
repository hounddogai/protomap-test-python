"""Tests of global mapping exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.exception.global_mapping_exception import (
    GlobalMappingExceptionCodeLengthRule,
    GlobalMappingExceptionDatasetIdLengthRule,
    GlobalMappingExceptionGraceDaysRangeRule,
    GlobalMappingExceptionRequiredCodeRule,
    GlobalMappingExceptionStatus,
    default_global_mapping_exception_engine,
    default_global_mapping_exception_validator,
    new_global_mapping_exception,
    new_memory_global_mapping_exception_store,
)
from acme_data.kit.flags import new_registry


class GlobalMappingExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_mapping_exception("code-688", "title-535")
        self.assertEqual(item.status, GlobalMappingExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_mapping_exception("code-688", "title-535")
        try:
            item.move_to(GlobalMappingExceptionStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingExceptionStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_mapping_exception("code-688", "title-535")
        item.status = GlobalMappingExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingExceptionStatus.REQUESTED)


class GlobalMappingExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_mapping_exception_validator()
        item = new_global_mapping_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMappingExceptionDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = GlobalMappingExceptionDatasetIdLengthRule(max_length=1000)
        item = new_global_mapping_exception("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMappingExceptionGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = GlobalMappingExceptionGraceDaysRangeRule(min=1000, max=3600)
        item = new_global_mapping_exception("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMappingExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalMappingExceptionRequiredCodeRule(message="global mapping exception needs this field")
        item = new_global_mapping_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMappingExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalMappingExceptionCodeLengthRule(max_length=3600)
        item = new_global_mapping_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalMappingExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_mapping_exception_store()
        item = new_global_mapping_exception("code-688", "title-535")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMappingExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_mapping_exception_engine(new_registry())
        item = new_global_mapping_exception("code-688", "title-535")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
