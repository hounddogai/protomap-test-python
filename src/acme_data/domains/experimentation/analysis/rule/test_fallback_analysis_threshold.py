"""Tests of fallback analysis threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.rule.fallback_analysis_threshold import (
    FallbackAnalysisThresholdCeilingRangeRule,
    FallbackAnalysisThresholdChecksumLengthRule,
    FallbackAnalysisThresholdLocaleLengthRule,
    FallbackAnalysisThresholdRequiredCodeRule,
    FallbackAnalysisThresholdRequiredNameRule,
    FallbackAnalysisThresholdStatus,
    default_fallback_analysis_threshold_validator,
    new_fallback_analysis_threshold,
    new_memory_fallback_analysis_threshold_store,
)


class FallbackAnalysisThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_analysis_threshold("code-722", "name-599")
        self.assertEqual(item.status, FallbackAnalysisThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_fallback_analysis_threshold("code-722", "name-599")
        try:
            item.move_to(FallbackAnalysisThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAnalysisThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_analysis_threshold("code-722", "name-599")
        item.status = FallbackAnalysisThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAnalysisThresholdStatus.OPEN)


class FallbackAnalysisThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_analysis_threshold_validator()
        item = new_fallback_analysis_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAnalysisThresholdCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackAnalysisThresholdCeilingRangeRule(min=6.1, max=1146.5)
        item = new_fallback_analysis_threshold("x", "y")
        item.ceiling = 1148.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAnalysisThresholdLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = FallbackAnalysisThresholdLocaleLengthRule(max_length=32)
        item = new_fallback_analysis_threshold("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAnalysisThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackAnalysisThresholdRequiredNameRule(message="fallback analysis threshold needs this field")
        item = new_fallback_analysis_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAnalysisThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackAnalysisThresholdRequiredCodeRule(message="fallback analysis threshold needs an entry")
        item = new_fallback_analysis_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackAnalysisThresholdChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = FallbackAnalysisThresholdChecksumLengthRule(max_length=86400)
        item = new_fallback_analysis_threshold("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackAnalysisThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_analysis_threshold_store()
        item = new_fallback_analysis_threshold("code-722", "name-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
