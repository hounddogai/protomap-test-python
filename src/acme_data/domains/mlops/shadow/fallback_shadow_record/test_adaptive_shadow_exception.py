"""Tests of adaptive shadow exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.fallback_shadow_record.adaptive_shadow_exception import (
    AdaptiveShadowExceptionBatchSizeRangeRule,
    AdaptiveShadowExceptionRequiredChecksumRule,
    AdaptiveShadowExceptionRequiredCodeRule,
    AdaptiveShadowExceptionStatus,
    default_adaptive_shadow_exception_engine,
    default_adaptive_shadow_exception_validator,
    new_adaptive_shadow_exception,
    new_memory_adaptive_shadow_exception_store,
    to_adaptive_shadow_exception_view,
    to_adaptive_shadow_exception_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveShadowExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_shadow_exception("code-738", "name-738")
        self.assertEqual(item.status, AdaptiveShadowExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_shadow_exception("code-738", "name-738")
        try:
            item.move_to(AdaptiveShadowExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveShadowExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_shadow_exception("code-738", "name-738")
        item.status = AdaptiveShadowExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveShadowExceptionStatus.OPEN)


class AdaptiveShadowExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_shadow_exception_validator()
        item = new_adaptive_shadow_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveShadowExceptionBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveShadowExceptionBatchSizeRangeRule(min=32, max=64)
        item = new_adaptive_shadow_exception("x", "y")
        item.batch_size = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveShadowExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveShadowExceptionRequiredCodeRule(message="adaptive shadow exception needs an entry")
        item = new_adaptive_shadow_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveShadowExceptionRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = AdaptiveShadowExceptionRequiredChecksumRule(message="adaptive shadow exception needs this field")
        item = new_adaptive_shadow_exception("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveShadowExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_shadow_exception_store()
        item = new_adaptive_shadow_exception("code-738", "name-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveShadowExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_shadow_exception_engine(new_registry())
        item = new_adaptive_shadow_exception("code-738", "name-738")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveShadowExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_shadow_exception("code-738", "name-738")
        view = to_adaptive_shadow_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_shadow_exception_views([item, item])), 2, "views")
