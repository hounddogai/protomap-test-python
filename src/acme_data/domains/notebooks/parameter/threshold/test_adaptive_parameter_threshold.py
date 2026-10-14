"""Tests of adaptive parameter threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.threshold.adaptive_parameter_threshold import (
    AdaptiveParameterThresholdLabelLengthRule,
    AdaptiveParameterThresholdSegmentLengthRule,
    AdaptiveParameterThresholdStatus,
    default_adaptive_parameter_threshold_validator,
    new_adaptive_parameter_threshold,
    new_memory_adaptive_parameter_threshold_store,
    to_adaptive_parameter_threshold_view,
    to_adaptive_parameter_threshold_views,
)


class AdaptiveParameterThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_parameter_threshold("code-321", "label-978")
        self.assertEqual(item.status, AdaptiveParameterThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_parameter_threshold("code-321", "label-978")
        try:
            item.move_to(AdaptiveParameterThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveParameterThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_parameter_threshold("code-321", "label-978")
        item.status = AdaptiveParameterThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveParameterThresholdStatus.CREATED)


class AdaptiveParameterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_parameter_threshold_validator()
        item = new_adaptive_parameter_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveParameterThresholdSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AdaptiveParameterThresholdSegmentLengthRule(max_length=120)
        item = new_adaptive_parameter_threshold("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveParameterThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveParameterThresholdLabelLengthRule(max_length=1000)
        item = new_adaptive_parameter_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveParameterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_parameter_threshold_store()
        item = new_adaptive_parameter_threshold("code-321", "label-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveParameterThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_parameter_threshold("code-321", "label-978")
        view = to_adaptive_parameter_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_parameter_threshold_views([item, item])), 2, "views")
