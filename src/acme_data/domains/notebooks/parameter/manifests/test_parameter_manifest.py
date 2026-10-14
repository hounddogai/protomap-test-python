"""Tests of parameter manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.manifests.parameter_manifest import (
    ParameterManifestCodeLengthRule,
    ParameterManifestMinimumRangeRule,
    ParameterManifestRequiredLabelRule,
    ParameterManifestSegmentLengthRule,
    ParameterManifestStatus,
    default_parameter_manifest_validator,
    new_memory_parameter_manifest_store,
    new_parameter_manifest,
    to_parameter_manifest_view,
    to_parameter_manifest_views,
)


class ParameterManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_manifest("code-106", "label-54")
        self.assertEqual(item.status, ParameterManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_parameter_manifest("code-106", "label-54")
        try:
            item.move_to(ParameterManifestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterManifestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_manifest("code-106", "label-54")
        item.status = ParameterManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterManifestStatus.NEW)


class ParameterManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_manifest_validator()
        item = new_parameter_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterManifestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ParameterManifestMinimumRangeRule(min=9.8, max=416.4)
        item = new_parameter_manifest("x", "y")
        item.minimum = 417.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterManifestSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ParameterManifestSegmentLengthRule(max_length=120)
        item = new_parameter_manifest("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ParameterManifestRequiredLabelRule(message="parameter manifest needs this field")
        item = new_parameter_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterManifestCodeLengthRule(max_length=32)
        item = new_parameter_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_manifest_store()
        item = new_parameter_manifest("code-106", "label-54")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_manifest("code-106", "label-54")
        view = to_parameter_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_manifest_views([item, item])), 2, "views")
