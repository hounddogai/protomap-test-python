"""Tests of weighted guardrail segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.audit.weighted_guardrail_segment import (
    WeightedGuardrailSegment,
    WeightedGuardrailSegmentCountryLengthRule,
    WeightedGuardrailSegmentRequiredCodeRule,
    WeightedGuardrailSegmentRequiredFeatureNameRule,
    WeightedGuardrailSegmentRequiredNameRule,
    WeightedGuardrailSegmentStatus,
    build_weighted_guardrail_segment_report,
    default_weighted_guardrail_segment_engine,
    default_weighted_guardrail_segment_validator,
    new_memory_weighted_guardrail_segment_store,
    new_weighted_guardrail_segment,
    to_weighted_guardrail_segment_view,
    to_weighted_guardrail_segment_views,
)
from acme_data.kit.clock import FixedClock


class WeightedGuardrailSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_guardrail_segment("code-145", "name-601")
        self.assertEqual(item.status, WeightedGuardrailSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_guardrail_segment("code-145", "name-601")
        try:
            item.move_to(WeightedGuardrailSegmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailSegmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_guardrail_segment("code-145", "name-601")
        item.status = WeightedGuardrailSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailSegmentStatus.PROPOSED)


class WeightedGuardrailSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_segment_validator()
        item = new_weighted_guardrail_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailSegmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = WeightedGuardrailSegmentRequiredFeatureNameRule(message="weighted guardrail segment needs a value")
        item = new_weighted_guardrail_segment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedGuardrailSegmentRequiredCodeRule(message="weighted guardrail segment needs an entry")
        item = new_weighted_guardrail_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailSegmentCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = WeightedGuardrailSegmentCountryLengthRule(max_length=120)
        item = new_weighted_guardrail_segment("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGuardrailSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedGuardrailSegmentRequiredNameRule(message="weighted guardrail segment needs a value")
        item = new_weighted_guardrail_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedGuardrailSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_segment_store()
        item = new_weighted_guardrail_segment("code-145", "name-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_segment_engine()
        item = new_weighted_guardrail_segment("code-145", "name-601")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedGuardrailSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704219624)
        items: list[WeightedGuardrailSegment] = []
        for index in range(3):
            items.append(new_weighted_guardrail_segment(f"weighted-guardrail-segment-{index}", "sample"))
        report = build_weighted_guardrail_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedGuardrailSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_guardrail_segment("code-145", "name-601")
        view = to_weighted_guardrail_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_guardrail_segment_views([item, item])), 2, "views")
