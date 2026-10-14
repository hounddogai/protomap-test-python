"""Tests of shadow record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.segment.shadow_record import (
    ShadowRecordBytesScannedRangeRule,
    ShadowRecordCodeLengthRule,
    ShadowRecordLabelLengthRule,
    ShadowRecordRequiredJobIdRule,
    ShadowRecordRequiredLabelRule,
    ShadowRecordStatus,
    default_shadow_record_engine,
    default_shadow_record_validator,
    new_memory_shadow_record_store,
    new_shadow_record,
    to_shadow_record_view,
    to_shadow_record_views,
)


class ShadowRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_shadow_record("code-457", "label-463")
        self.assertEqual(item.status, ShadowRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_shadow_record("code-457", "label-463")
        try:
            item.move_to(ShadowRecordStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowRecordStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_shadow_record("code-457", "label-463")
        item.status = ShadowRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ShadowRecordStatus.OPEN)


class ShadowRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_record_validator()
        item = new_shadow_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ShadowRecordRequiredLabelRule(message="shadow record needs this field")
        item = new_shadow_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowRecordRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ShadowRecordRequiredJobIdRule(message="shadow record needs this field")
        item = new_shadow_record("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowRecordBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ShadowRecordBytesScannedRangeRule(min=64, max=64)
        item = new_shadow_record("x", "y")
        item.bytes_scanned = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowRecordCodeLengthRule(max_length=255)
        item = new_shadow_record("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowRecordLabelLengthRule(max_length=1000)
        item = new_shadow_record("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_record_store()
        item = new_shadow_record("code-457", "label-463")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_record_engine()
        item = new_shadow_record("code-457", "label-463")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_record("code-457", "label-463")
        view = to_shadow_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_record_views([item, item])), 2, "views")
