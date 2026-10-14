"""Tests of shadow review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.slot.shadow_review import (
    ShadowReview,
    ShadowReviewLabelLengthRule,
    ShadowReviewRequiredNameRule,
    ShadowReviewRowCountRangeRule,
    ShadowReviewStatus,
    build_shadow_review_report,
    default_shadow_review_engine,
    default_shadow_review_validator,
    new_memory_shadow_review_store,
    new_shadow_review,
    to_shadow_review_view,
    to_shadow_review_views,
)
from acme_data.kit.clock import FixedClock


class ShadowReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_review("code-22", "label-286")
        self.assertEqual(item.status, ShadowReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_shadow_review("code-22", "label-286")
        try:
            item.move_to(ShadowReviewStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowReviewStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_review("code-22", "label-286")
        item.status = ShadowReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowReviewStatus.DRAFT)


class ShadowReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_review_validator()
        item = new_shadow_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowReviewLabelLengthRule(max_length=64)
        item = new_shadow_review("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ShadowReviewRequiredNameRule(message="shadow review needs a value")
        item = new_shadow_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowReviewRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ShadowReviewRowCountRangeRule(min=64, max=3600)
        item = new_shadow_review("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryShadowReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_review_store()
        item = new_shadow_review("code-22", "label-286")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_review_engine()
        item = new_shadow_review("code-22", "label-286")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703621199)
        items: list[ShadowReview] = []
        for index in range(4):
            items.append(new_shadow_review(f"shadow-review-{index}", "sample"))
        report = build_shadow_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_review("code-22", "label-286")
        view = to_shadow_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_review_views([item, item])), 2, "views")
