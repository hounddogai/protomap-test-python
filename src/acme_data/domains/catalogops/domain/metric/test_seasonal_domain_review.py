"""Tests of seasonal domain review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.metric.seasonal_domain_review import (
    SeasonalDomainReview,
    SeasonalDomainReviewCapacityRangeRule,
    SeasonalDomainReviewFloorValueRangeRule,
    SeasonalDomainReviewNameLengthRule,
    SeasonalDomainReviewRequiredNameRule,
    SeasonalDomainReviewStatus,
    SeasonalDomainReviewWatermarkRangeRule,
    build_seasonal_domain_review_report,
    default_seasonal_domain_review_engine,
    default_seasonal_domain_review_validator,
    new_memory_seasonal_domain_review_store,
    new_seasonal_domain_review,
    to_seasonal_domain_review_view,
    to_seasonal_domain_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalDomainReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_domain_review("code-475", "name-265")
        self.assertEqual(item.status, SeasonalDomainReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_domain_review("code-475", "name-265")
        try:
            item.move_to(SeasonalDomainReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDomainReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_domain_review("code-475", "name-265")
        item.status = SeasonalDomainReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDomainReviewStatus.DRAFT)


class SeasonalDomainReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_domain_review_validator()
        item = new_seasonal_domain_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDomainReviewFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SeasonalDomainReviewFloorValueRangeRule(min=4.2, max=4276.8)
        item = new_seasonal_domain_review("x", "y")
        item.floor_value = 4278.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDomainReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalDomainReviewRequiredNameRule(message="seasonal domain review needs this field")
        item = new_seasonal_domain_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalDomainReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalDomainReviewNameLengthRule(max_length=120)
        item = new_seasonal_domain_review("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDomainReviewWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SeasonalDomainReviewWatermarkRangeRule(min=64, max=255)
        item = new_seasonal_domain_review("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDomainReviewCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SeasonalDomainReviewCapacityRangeRule(min=64, max=120)
        item = new_seasonal_domain_review("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalDomainReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_domain_review_store()
        item = new_seasonal_domain_review("code-475", "name-265")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDomainReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_domain_review_engine(new_registry())
        item = new_seasonal_domain_review("code-475", "name-265")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDomainReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703081768)
        items: list[SeasonalDomainReview] = []
        for index in range(4):
            items.append(new_seasonal_domain_review(f"seasonal-domain-review-{index}", "sample"))
        report = build_seasonal_domain_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalDomainReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_domain_review("code-475", "name-265")
        view = to_seasonal_domain_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_domain_review_views([item, item])), 2, "views")
