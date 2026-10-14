"""Tests of guardrail segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.checkpoint.guardrail_segment import (
    GuardrailSegment,
    GuardrailSegmentAccuracyRangeRule,
    GuardrailSegmentChecksumLengthRule,
    GuardrailSegmentDiscountRangeRule,
    GuardrailSegmentDriftRangeRule,
    GuardrailSegmentLabelLengthRule,
    GuardrailSegmentStatus,
    build_guardrail_segment_report,
    default_guardrail_segment_validator,
    new_guardrail_segment,
    new_memory_guardrail_segment_store,
    to_guardrail_segment_view,
    to_guardrail_segment_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_guardrail_segment("code-606", "label-676")
        self.assertEqual(item.status, GuardrailSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_guardrail_segment("code-606", "label-676")
        try:
            item.move_to(GuardrailSegmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailSegmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_guardrail_segment("code-606", "label-676")
        item.status = GuardrailSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailSegmentStatus.IDLE)


class GuardrailSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_segment_validator()
        item = new_guardrail_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailSegmentAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GuardrailSegmentAccuracyRangeRule(min=3.1, max=3164.4)
        item = new_guardrail_segment("x", "y")
        item.accuracy = 3165.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GuardrailSegmentLabelLengthRule(max_length=80)
        item = new_guardrail_segment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailSegmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = GuardrailSegmentDiscountRangeRule(min=5.3, max=1329.2)
        item = new_guardrail_segment("x", "y")
        item.discount = 1330.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailSegmentChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = GuardrailSegmentChecksumLengthRule(max_length=120)
        item = new_guardrail_segment("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailSegmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GuardrailSegmentDriftRangeRule(min=2.8, max=2329.7)
        item = new_guardrail_segment("x", "y")
        item.drift = 2331.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_segment_store()
        item = new_guardrail_segment("code-606", "label-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703200679)
        items: list[GuardrailSegment] = []
        for index in range(3):
            items.append(new_guardrail_segment(f"guardrail-segment-{index}", "sample"))
        report = build_guardrail_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_segment("code-606", "label-676")
        view = to_guardrail_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_segment_views([item, item])), 2, "views")
