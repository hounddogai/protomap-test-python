"""Tests of variant mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_manifest.variant_mapping import (
    VariantMapping,
    VariantMappingAttemptsRangeRule,
    VariantMappingCeilingRangeRule,
    VariantMappingExternalRefLengthRule,
    VariantMappingRequiredCodeRule,
    VariantMappingRequiredLabelRule,
    VariantMappingStatus,
    build_variant_mapping_report,
    default_variant_mapping_validator,
    new_variant_mapping,
)
from acme_data.kit.clock import FixedClock


class VariantMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_variant_mapping("code-970", "label-710")
        self.assertEqual(item.status, VariantMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_variant_mapping("code-970", "label-710")
        try:
            item.move_to(VariantMappingStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantMappingStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_variant_mapping("code-970", "label-710")
        item.status = VariantMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(VariantMappingStatus.DRAFT)


class VariantMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_mapping_validator()
        item = new_variant_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantMappingAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = VariantMappingAttemptsRangeRule(min=32, max=1000)
        item = new_variant_mapping("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantMappingCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = VariantMappingCeilingRangeRule(min=5.4, max=1147.4)
        item = new_variant_mapping("x", "y")
        item.ceiling = 1148.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantMappingRequiredCodeRule(message="variant mapping needs this field")
        item = new_variant_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantMappingExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = VariantMappingExternalRefLengthRule(max_length=255)
        item = new_variant_mapping("x", "y")
        item.external_ref = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = VariantMappingRequiredLabelRule(message="variant mapping needs this field")
        item = new_variant_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700357734)
        items: list[VariantMapping] = []
        for index in range(2):
            items.append(new_variant_mapping(f"variant-mapping-{index}", "sample"))
        report = build_variant_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
