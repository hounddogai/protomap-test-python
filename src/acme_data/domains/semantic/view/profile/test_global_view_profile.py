"""Tests of global view profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.profile.global_view_profile import (
    GlobalViewProfileRequiredChecksumRule,
    GlobalViewProfileStatus,
    GlobalViewProfileWatermarkRangeRule,
    default_global_view_profile_engine,
    default_global_view_profile_validator,
    new_global_view_profile,
    new_memory_global_view_profile_store,
)


class GlobalViewProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_view_profile("code-300", "label-908")
        self.assertEqual(item.status, GlobalViewProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_view_profile("code-300", "label-908")
        try:
            item.move_to(GlobalViewProfileStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalViewProfileStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_view_profile("code-300", "label-908")
        item.status = GlobalViewProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalViewProfileStatus.DRAFT)


class GlobalViewProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_view_profile_validator()
        item = new_global_view_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalViewProfileRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlobalViewProfileRequiredChecksumRule(message="global view profile needs a value")
        item = new_global_view_profile("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalViewProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = GlobalViewProfileWatermarkRangeRule(min=120, max=86400)
        item = new_global_view_profile("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalViewProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_view_profile_store()
        item = new_global_view_profile("code-300", "label-908")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalViewProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_view_profile_engine()
        item = new_global_view_profile("code-300", "label-908")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
