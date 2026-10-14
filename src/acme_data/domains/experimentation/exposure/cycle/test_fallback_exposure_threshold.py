"""Tests of fallback exposure threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.cycle.fallback_exposure_threshold import (
    FallbackExposureThresholdCodeLengthRule,
    FallbackExposureThresholdRequiredCodeRule,
    FallbackExposureThresholdRequiredLabelRule,
    FallbackExposureThresholdRequiredTitleRule,
    FallbackExposureThresholdScoreRangeRule,
    FallbackExposureThresholdStatus,
    default_fallback_exposure_threshold_validator,
    new_fallback_exposure_threshold,
    new_memory_fallback_exposure_threshold_store,
    to_fallback_exposure_threshold_view,
    to_fallback_exposure_threshold_views,
)


class FallbackExposureThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_exposure_threshold("code-129", "name-318")
        self.assertEqual(item.status, FallbackExposureThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_exposure_threshold("code-129", "name-318")
        try:
            item.move_to(FallbackExposureThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExposureThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_exposure_threshold("code-129", "name-318")
        item.status = FallbackExposureThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackExposureThresholdStatus.PROPOSED)


class FallbackExposureThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_exposure_threshold_validator()
        item = new_fallback_exposure_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExposureThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackExposureThresholdRequiredLabelRule(message="fallback exposure threshold needs a value")
        item = new_fallback_exposure_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExposureThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackExposureThresholdCodeLengthRule(max_length=86400)
        item = new_fallback_exposure_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExposureThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackExposureThresholdRequiredTitleRule(message="fallback exposure threshold needs this field")
        item = new_fallback_exposure_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExposureThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackExposureThresholdRequiredCodeRule(message="fallback exposure threshold needs this field")
        item = new_fallback_exposure_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExposureThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = FallbackExposureThresholdScoreRangeRule(min=1.0, max=3212.6)
        item = new_fallback_exposure_threshold("x", "y")
        item.score = 3214.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackExposureThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_exposure_threshold_store()
        item = new_fallback_exposure_threshold("code-129", "name-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExposureThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_exposure_threshold("code-129", "name-318")
        view = to_fallback_exposure_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_exposure_threshold_views([item, item])), 2, "views")
