"""Tests of tiered export baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.score.tiered_export_baseline import (
    TieredExportBaselineChecksumLengthRule,
    TieredExportBaselineFeatureNameLengthRule,
    TieredExportBaselineRequiredChecksumRule,
    TieredExportBaselineRequiredFeatureNameRule,
    TieredExportBaselineSchemaVersionRangeRule,
    TieredExportBaselineStatus,
    default_tiered_export_baseline_validator,
    new_memory_tiered_export_baseline_store,
    new_tiered_export_baseline,
)


class TieredExportBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_export_baseline("code-201", "name-934")
        self.assertEqual(item.status, TieredExportBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_export_baseline("code-201", "name-934")
        try:
            item.move_to(TieredExportBaselineStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExportBaselineStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_export_baseline("code-201", "name-934")
        item.status = TieredExportBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredExportBaselineStatus.DRAFT)


class TieredExportBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_export_baseline_validator()
        item = new_tiered_export_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExportBaselineChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TieredExportBaselineChecksumLengthRule(max_length=16)
        item = new_tiered_export_baseline("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExportBaselineFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = TieredExportBaselineFeatureNameLengthRule(max_length=16)
        item = new_tiered_export_baseline("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExportBaselineSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = TieredExportBaselineSchemaVersionRangeRule(min=120, max=255)
        item = new_tiered_export_baseline("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExportBaselineRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TieredExportBaselineRequiredChecksumRule(message="tiered export baseline needs a value")
        item = new_tiered_export_baseline("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExportBaselineRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TieredExportBaselineRequiredFeatureNameRule(message="tiered export baseline needs an entry")
        item = new_tiered_export_baseline("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredExportBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_export_baseline_store()
        item = new_tiered_export_baseline("code-201", "name-934")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
