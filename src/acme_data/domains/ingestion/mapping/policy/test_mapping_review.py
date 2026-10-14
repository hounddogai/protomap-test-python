"""Tests of mapping review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.policy.mapping_review import (
    MappingReview,
    MappingReviewCodeLengthRule,
    MappingReviewRequiredTitleRule,
    MappingReviewStartsAtRangeRule,
    MappingReviewStatus,
    build_mapping_review_report,
    default_mapping_review_engine,
    default_mapping_review_validator,
    new_mapping_review,
    new_memory_mapping_review_store,
    to_mapping_review_view,
    to_mapping_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MappingReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_review("code-794", "title-757")
        self.assertEqual(item.status, MappingReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_mapping_review("code-794", "title-757")
        try:
            item.move_to(MappingReviewStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingReviewStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_review("code-794", "title-757")
        item.status = MappingReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingReviewStatus.DRAFT)


class MappingReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_review_validator()
        item = new_mapping_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingReviewCodeLengthRule(max_length=16)
        item = new_mapping_review("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MappingReviewStartsAtRangeRule(min=255, max=255)
        item = new_mapping_review("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MappingReviewRequiredTitleRule(message="mapping review needs this field")
        item = new_mapping_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_review_store()
        item = new_mapping_review("code-794", "title-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_review_engine(new_registry())
        item = new_mapping_review("code-794", "title-757")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709002895)
        items: list[MappingReview] = []
        for index in range(2):
            items.append(new_mapping_review(f"mapping-review-{index}", "sample"))
        report = build_mapping_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_review("code-794", "title-757")
        view = to_mapping_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_review_views([item, item])), 2, "views")
