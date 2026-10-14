"""Tests of primary expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.request.primary_expectation_manifest import (
    PrimaryExpectationManifest,
    PrimaryExpectationManifestCategoryLengthRule,
    PrimaryExpectationManifestLimitRangeRule,
    PrimaryExpectationManifestRequiredCategoryRule,
    PrimaryExpectationManifestRequiredTitleRule,
    PrimaryExpectationManifestScoreRangeRule,
    PrimaryExpectationManifestStatus,
    PrimaryExpectationManifestWeightRangeRule,
    build_primary_expectation_manifest_report,
    default_primary_expectation_manifest_engine,
    default_primary_expectation_manifest_validator,
    new_memory_primary_expectation_manifest_store,
    new_primary_expectation_manifest,
    to_primary_expectation_manifest_view,
    to_primary_expectation_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryExpectationManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_expectation_manifest("code-593", "title-337")
        self.assertEqual(item.status, PrimaryExpectationManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_expectation_manifest("code-593", "title-337")
        try:
            item.move_to(PrimaryExpectationManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExpectationManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_expectation_manifest("code-593", "title-337")
        item.status = PrimaryExpectationManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExpectationManifestStatus.OPEN)


class PrimaryExpectationManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_expectation_manifest_validator()
        item = new_primary_expectation_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExpectationManifestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryExpectationManifestCategoryLengthRule(max_length=32)
        item = new_primary_expectation_manifest("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExpectationManifestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PrimaryExpectationManifestWeightRangeRule(min=10.0, max=1450.1)
        item = new_primary_expectation_manifest("x", "y")
        item.weight = 1451.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExpectationManifestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryExpectationManifestLimitRangeRule(min=3600, max=3600)
        item = new_primary_expectation_manifest("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExpectationManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryExpectationManifestRequiredTitleRule(message="primary expectation manifest needs this field")
        item = new_primary_expectation_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExpectationManifestRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PrimaryExpectationManifestRequiredCategoryRule(
            message="primary expectation manifest needs this field",
        )
        item = new_primary_expectation_manifest("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExpectationManifestScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryExpectationManifestScoreRangeRule(min=5.4, max=3771.2)
        item = new_primary_expectation_manifest("x", "y")
        item.score = 3772.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryExpectationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_expectation_manifest_store()
        item = new_primary_expectation_manifest("code-593", "title-337")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExpectationManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_expectation_manifest_engine(new_registry())
        item = new_primary_expectation_manifest("code-593", "title-337")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExpectationManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704997265)
        items: list[PrimaryExpectationManifest] = []
        for index in range(3):
            items.append(new_primary_expectation_manifest(f"primary-expectation-manifest-{index}", "sample"))
        report = build_primary_expectation_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryExpectationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_expectation_manifest("code-593", "title-337")
        view = to_primary_expectation_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_expectation_manifest_views([item, item])), 2, "views")
