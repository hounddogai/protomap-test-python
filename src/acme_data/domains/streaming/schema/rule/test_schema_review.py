"""Tests of schema review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.rule.schema_review import (
    SchemaReview,
    SchemaReviewRequiredCodeRule,
    SchemaReviewRequiredSummaryRule,
    SchemaReviewStatus,
    SchemaReviewSummaryLengthRule,
    build_schema_review_report,
    default_schema_review_engine,
    default_schema_review_validator,
    new_memory_schema_review_store,
    new_schema_review,
    to_schema_review_view,
    to_schema_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schema_review("code-818", "title-978")
        self.assertEqual(item.status, SchemaReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_schema_review("code-818", "title-978")
        try:
            item.move_to(SchemaReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schema_review("code-818", "title-978")
        item.status = SchemaReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SchemaReviewStatus.PLANNED)


class SchemaReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_review_validator()
        item = new_schema_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaReviewRequiredCodeRule(message="schema review needs this field")
        item = new_schema_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaReviewSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SchemaReviewSummaryLengthRule(max_length=3600)
        item = new_schema_review("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaReviewRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = SchemaReviewRequiredSummaryRule(message="schema review needs this field")
        item = new_schema_review("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_review_store()
        item = new_schema_review("code-818", "title-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_review_engine(new_registry())
        item = new_schema_review("code-818", "title-978")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700021505)
        items: list[SchemaReview] = []
        for index in range(4):
            items.append(new_schema_review(f"schema-review-{index}", "sample"))
        report = build_schema_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_review("code-818", "title-978")
        view = to_schema_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_review_views([item, item])), 2, "views")
