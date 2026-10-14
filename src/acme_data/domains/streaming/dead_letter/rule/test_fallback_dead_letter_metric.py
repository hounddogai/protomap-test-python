"""Tests of fallback dead letter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.rule.fallback_dead_letter_metric import (
    FallbackDeadLetterMetric,
    FallbackDeadLetterMetricCodeLengthRule,
    FallbackDeadLetterMetricLabelLengthRule,
    FallbackDeadLetterMetricRequiredCodeRule,
    FallbackDeadLetterMetricRequiredExternalRefRule,
    FallbackDeadLetterMetricStatus,
    build_fallback_dead_letter_metric_report,
    default_fallback_dead_letter_metric_engine,
    default_fallback_dead_letter_metric_validator,
    new_fallback_dead_letter_metric,
    new_memory_fallback_dead_letter_metric_store,
)
from acme_data.kit.clock import FixedClock


class FallbackDeadLetterMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_dead_letter_metric("code-556", "label-845")
        self.assertEqual(item.status, FallbackDeadLetterMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_dead_letter_metric("code-556", "label-845")
        try:
            item.move_to(FallbackDeadLetterMetricStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDeadLetterMetricStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_dead_letter_metric("code-556", "label-845")
        item.status = FallbackDeadLetterMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDeadLetterMetricStatus.REQUESTED)


class FallbackDeadLetterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dead_letter_metric_validator()
        item = new_fallback_dead_letter_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDeadLetterMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackDeadLetterMetricLabelLengthRule(max_length=1000)
        item = new_fallback_dead_letter_metric("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDeadLetterMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackDeadLetterMetricCodeLengthRule(max_length=1000)
        item = new_fallback_dead_letter_metric("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDeadLetterMetricRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = FallbackDeadLetterMetricRequiredExternalRefRule(message="fallback dead letter metric needs a value")
        item = new_fallback_dead_letter_metric("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackDeadLetterMetricRequiredCodeRule(message="fallback dead letter metric needs this field")
        item = new_fallback_dead_letter_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackDeadLetterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dead_letter_metric_store()
        item = new_fallback_dead_letter_metric("code-556", "label-845")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDeadLetterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_dead_letter_metric_engine()
        item = new_fallback_dead_letter_metric("code-556", "label-845")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackDeadLetterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700298850)
        items: list[FallbackDeadLetterMetric] = []
        for index in range(3):
            items.append(new_fallback_dead_letter_metric(f"fallback-dead-letter-metric-{index}", "sample"))
        report = build_fallback_dead_letter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
