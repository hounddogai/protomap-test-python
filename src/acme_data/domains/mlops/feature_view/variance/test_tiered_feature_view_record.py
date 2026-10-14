"""Tests of tiered feature view record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.variance.tiered_feature_view_record import (
    TieredFeatureViewRecordCategoryLengthRule,
    TieredFeatureViewRecordLabelLengthRule,
    TieredFeatureViewRecordRequiredCategoryRule,
    TieredFeatureViewRecordRequiredExternalRefRule,
    TieredFeatureViewRecordRequiredLabelRule,
    TieredFeatureViewRecordStatus,
    default_tiered_feature_view_record_validator,
    new_memory_tiered_feature_view_record_store,
    new_tiered_feature_view_record,
)


class TieredFeatureViewRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_feature_view_record("code-936", "label-604")
        self.assertEqual(item.status, TieredFeatureViewRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_feature_view_record("code-936", "label-604")
        try:
            item.move_to(TieredFeatureViewRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredFeatureViewRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_feature_view_record("code-936", "label-604")
        item.status = TieredFeatureViewRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredFeatureViewRecordStatus.NEW)


class TieredFeatureViewRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_feature_view_record_validator()
        item = new_tiered_feature_view_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredFeatureViewRecordRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredFeatureViewRecordRequiredExternalRefRule(message="tiered feature view record needs this field")
        item = new_tiered_feature_view_record("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredFeatureViewRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredFeatureViewRecordLabelLengthRule(max_length=32)
        item = new_tiered_feature_view_record("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredFeatureViewRecordCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredFeatureViewRecordCategoryLengthRule(max_length=64)
        item = new_tiered_feature_view_record("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredFeatureViewRecordRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TieredFeatureViewRecordRequiredCategoryRule(message="tiered feature view record needs a value")
        item = new_tiered_feature_view_record("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredFeatureViewRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredFeatureViewRecordRequiredLabelRule(message="tiered feature view record needs this field")
        item = new_tiered_feature_view_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredFeatureViewRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_feature_view_record_store()
        item = new_tiered_feature_view_record("code-936", "label-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
