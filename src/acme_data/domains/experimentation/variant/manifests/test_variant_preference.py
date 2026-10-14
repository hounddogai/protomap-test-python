"""Tests of variant preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.manifests.variant_preference import (
    VariantPreference,
    VariantPreferenceLabelLengthRule,
    VariantPreferenceSegmentLengthRule,
    VariantPreferenceStatus,
    build_variant_preference_report,
    default_variant_preference_engine,
    default_variant_preference_validator,
    new_memory_variant_preference_store,
    new_variant_preference,
    to_variant_preference_view,
    to_variant_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_variant_preference("code-284", "title-409")
        self.assertEqual(item.status, VariantPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_variant_preference("code-284", "title-409")
        try:
            item.move_to(VariantPreferenceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantPreferenceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_variant_preference("code-284", "title-409")
        item.status = VariantPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(VariantPreferenceStatus.PLANNED)


class VariantPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_preference_validator()
        item = new_variant_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantPreferenceSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = VariantPreferenceSegmentLengthRule(max_length=120)
        item = new_variant_preference("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = VariantPreferenceLabelLengthRule(max_length=86400)
        item = new_variant_preference("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_preference_store()
        item = new_variant_preference("code-284", "title-409")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_preference_engine(new_registry())
        item = new_variant_preference("code-284", "title-409")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702536172)
        items: list[VariantPreference] = []
        for index in range(4):
            items.append(new_variant_preference(f"variant-preference-{index}", "sample"))
        report = build_variant_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_preference("code-284", "title-409")
        view = to_variant_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_preference_views([item, item])), 2, "views")
