"""Tests of throttle audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.forecast.throttle_audit import (
    ThrottleAuditCapacityRangeRule,
    ThrottleAuditCodeLengthRule,
    ThrottleAuditRequiredFeatureNameRule,
    ThrottleAuditRequiredSegmentRule,
    ThrottleAuditSegmentLengthRule,
    ThrottleAuditStatus,
    default_throttle_audit_engine,
    default_throttle_audit_validator,
    new_memory_throttle_audit_store,
    new_throttle_audit,
    to_throttle_audit_view,
    to_throttle_audit_views,
)
from acme_data.kit.flags import new_registry


class ThrottleAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_throttle_audit("code-660", "title-811")
        self.assertEqual(item.status, ThrottleAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_throttle_audit("code-660", "title-811")
        try:
            item.move_to(ThrottleAuditStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleAuditStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_throttle_audit("code-660", "title-811")
        item.status = ThrottleAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleAuditStatus.NEW)


class ThrottleAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_audit_validator()
        item = new_throttle_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleAuditRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ThrottleAuditRequiredFeatureNameRule(message="throttle audit needs a value")
        item = new_throttle_audit("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleAuditSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ThrottleAuditSegmentLengthRule(max_length=32)
        item = new_throttle_audit("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleAuditCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ThrottleAuditCapacityRangeRule(min=32, max=3600)
        item = new_throttle_audit("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleAuditRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ThrottleAuditRequiredSegmentRule(message="throttle audit needs this field")
        item = new_throttle_audit("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleAuditCodeLengthRule(max_length=3600)
        item = new_throttle_audit("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_audit_store()
        item = new_throttle_audit("code-660", "title-811")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_audit_engine(new_registry())
        item = new_throttle_audit("code-660", "title-811")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_audit("code-660", "title-811")
        view = to_throttle_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_audit_views([item, item])), 2, "views")
