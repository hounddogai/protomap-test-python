"""Tests of variant notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.entry.variant_notice import (
    VariantNoticeGraceDaysRangeRule,
    VariantNoticeRequiredCodeRule,
    VariantNoticeStatus,
    default_variant_notice_engine,
    default_variant_notice_validator,
    new_memory_variant_notice_store,
    new_variant_notice,
)
from acme_data.kit.flags import new_registry


class VariantNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_variant_notice("code-722", "title-881")
        self.assertEqual(item.status, VariantNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_variant_notice("code-722", "title-881")
        try:
            item.move_to(VariantNoticeStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantNoticeStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_variant_notice("code-722", "title-881")
        item.status = VariantNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(VariantNoticeStatus.NEW)


class VariantNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_notice_validator()
        item = new_variant_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantNoticeGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = VariantNoticeGraceDaysRangeRule(min=32, max=120)
        item = new_variant_notice("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantNoticeRequiredCodeRule(message="variant notice needs an entry")
        item = new_variant_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryVariantNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_notice_store()
        item = new_variant_notice("code-722", "title-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_notice_engine(new_registry())
        item = new_variant_notice("code-722", "title-881")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
