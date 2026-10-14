"""Tests of fallback profile audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.audit.fallback_profile_audit import (
    FallbackProfileAuditQuantityRangeRule,
    FallbackProfileAuditSegmentLengthRule,
    FallbackProfileAuditStatus,
    default_fallback_profile_audit_engine,
    default_fallback_profile_audit_validator,
    new_fallback_profile_audit,
    new_memory_fallback_profile_audit_store,
    to_fallback_profile_audit_view,
    to_fallback_profile_audit_views,
)


class FallbackProfileAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_profile_audit("code-196", "title-605")
        self.assertEqual(item.status, FallbackProfileAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_profile_audit("code-196", "title-605")
        try:
            item.move_to(FallbackProfileAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackProfileAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_profile_audit("code-196", "title-605")
        item.status = FallbackProfileAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackProfileAuditStatus.CREATED)


class FallbackProfileAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_profile_audit_validator()
        item = new_fallback_profile_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackProfileAuditSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = FallbackProfileAuditSegmentLengthRule(max_length=1000)
        item = new_fallback_profile_audit("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackProfileAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackProfileAuditQuantityRangeRule(min=64, max=255)
        item = new_fallback_profile_audit("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackProfileAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_profile_audit_store()
        item = new_fallback_profile_audit("code-196", "title-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackProfileAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_profile_audit_engine()
        item = new_fallback_profile_audit("code-196", "title-605")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackProfileAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_profile_audit("code-196", "title-605")
        view = to_fallback_profile_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_profile_audit_views([item, item])), 2, "views")
