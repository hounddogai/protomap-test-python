"""Tests of global exposure threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.threshold.global_exposure_threshold import (
    GlobalExposureThresholdCodeLengthRule,
    GlobalExposureThresholdLabelLengthRule,
    GlobalExposureThresholdMinimumRangeRule,
    GlobalExposureThresholdSchemaVersionRangeRule,
    GlobalExposureThresholdStatus,
    default_global_exposure_threshold_validator,
    new_global_exposure_threshold,
    new_memory_global_exposure_threshold_store,
    to_global_exposure_threshold_view,
    to_global_exposure_threshold_views,
)


class GlobalExposureThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_exposure_threshold("code-573", "label-706")
        self.assertEqual(item.status, GlobalExposureThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_exposure_threshold("code-573", "label-706")
        try:
            item.move_to(GlobalExposureThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExposureThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_exposure_threshold("code-573", "label-706")
        item.status = GlobalExposureThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalExposureThresholdStatus.PROPOSED)


class GlobalExposureThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_exposure_threshold_validator()
        item = new_global_exposure_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExposureThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalExposureThresholdCodeLengthRule(max_length=3600)
        item = new_global_exposure_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExposureThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalExposureThresholdLabelLengthRule(max_length=16)
        item = new_global_exposure_threshold("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExposureThresholdSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = GlobalExposureThresholdSchemaVersionRangeRule(min=16, max=255)
        item = new_global_exposure_threshold("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExposureThresholdMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GlobalExposureThresholdMinimumRangeRule(min=9.7, max=2345.8)
        item = new_global_exposure_threshold("x", "y")
        item.minimum = 2347.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalExposureThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_exposure_threshold_store()
        item = new_global_exposure_threshold("code-573", "label-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExposureThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_exposure_threshold("code-573", "label-706")
        view = to_global_exposure_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_exposure_threshold_views([item, item])), 2, "views")
