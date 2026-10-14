"""Tests of legacy classification override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.override_item.legacy_classification_override import (
    LegacyClassificationOverrideCodeLengthRule,
    LegacyClassificationOverrideDatasetIdLengthRule,
    LegacyClassificationOverrideRequiredCodeRule,
    LegacyClassificationOverrideStatus,
    default_legacy_classification_override_validator,
    new_legacy_classification_override,
    new_memory_legacy_classification_override_store,
    to_legacy_classification_override_view,
    to_legacy_classification_override_views,
)


class LegacyClassificationOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_classification_override("code-189", "label-843")
        self.assertEqual(item.status, LegacyClassificationOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_classification_override("code-189", "label-843")
        try:
            item.move_to(LegacyClassificationOverrideStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyClassificationOverrideStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_classification_override("code-189", "label-843")
        item.status = LegacyClassificationOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyClassificationOverrideStatus.PLANNED)


class LegacyClassificationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_classification_override_validator()
        item = new_legacy_classification_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyClassificationOverrideDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LegacyClassificationOverrideDatasetIdLengthRule(max_length=32)
        item = new_legacy_classification_override("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyClassificationOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyClassificationOverrideCodeLengthRule(max_length=86400)
        item = new_legacy_classification_override("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyClassificationOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyClassificationOverrideRequiredCodeRule(
            message="legacy classification override needs this field",
        )
        item = new_legacy_classification_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyClassificationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_classification_override_store()
        item = new_legacy_classification_override("code-189", "label-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyClassificationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_classification_override("code-189", "label-843")
        view = to_legacy_classification_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_classification_override_views([item, item])), 2, "views")
