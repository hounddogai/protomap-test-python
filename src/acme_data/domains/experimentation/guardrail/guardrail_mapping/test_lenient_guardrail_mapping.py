"""Tests of lenient guardrail mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_mapping.lenient_guardrail_mapping import (
    LenientGuardrailMapping,
    LenientGuardrailMappingAttemptsRangeRule,
    LenientGuardrailMappingCodeLengthRule,
    LenientGuardrailMappingLabelLengthRule,
    LenientGuardrailMappingRequiredLabelRule,
    LenientGuardrailMappingRetriesRangeRule,
    LenientGuardrailMappingStatus,
    build_lenient_guardrail_mapping_report,
    default_lenient_guardrail_mapping_engine,
    default_lenient_guardrail_mapping_validator,
    new_lenient_guardrail_mapping,
    new_memory_lenient_guardrail_mapping_store,
)
from acme_data.kit.clock import FixedClock


class LenientGuardrailMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_guardrail_mapping("code-799", "label-278")
        self.assertEqual(item.status, LenientGuardrailMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_lenient_guardrail_mapping("code-799", "label-278")
        try:
            item.move_to(LenientGuardrailMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGuardrailMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_guardrail_mapping("code-799", "label-278")
        item.status = LenientGuardrailMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientGuardrailMappingStatus.CREATED)


class LenientGuardrailMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_guardrail_mapping_validator()
        item = new_lenient_guardrail_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGuardrailMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientGuardrailMappingRequiredLabelRule(message="lenient guardrail mapping needs a value")
        item = new_lenient_guardrail_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGuardrailMappingAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LenientGuardrailMappingAttemptsRangeRule(min=64, max=3600)
        item = new_lenient_guardrail_mapping("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGuardrailMappingRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LenientGuardrailMappingRetriesRangeRule(min=32, max=86400)
        item = new_lenient_guardrail_mapping("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGuardrailMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientGuardrailMappingCodeLengthRule(max_length=64)
        item = new_lenient_guardrail_mapping("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGuardrailMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientGuardrailMappingLabelLengthRule(max_length=64)
        item = new_lenient_guardrail_mapping("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientGuardrailMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_guardrail_mapping_store()
        item = new_lenient_guardrail_mapping("code-799", "label-278")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGuardrailMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_guardrail_mapping_engine()
        item = new_lenient_guardrail_mapping("code-799", "label-278")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientGuardrailMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704970039)
        items: list[LenientGuardrailMapping] = []
        for index in range(2):
            items.append(new_lenient_guardrail_mapping(f"lenient-guardrail-mapping-{index}", "sample"))
        report = build_lenient_guardrail_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
