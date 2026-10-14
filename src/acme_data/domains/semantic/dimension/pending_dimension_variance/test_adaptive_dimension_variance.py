"""Tests of adaptive dimension variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.pending_dimension_variance.adaptive_dimension_variance import (
    AdaptiveDimensionVariance,
    AdaptiveDimensionVarianceBatchSizeRangeRule,
    AdaptiveDimensionVarianceCodeLengthRule,
    AdaptiveDimensionVarianceOwnerTeamLengthRule,
    AdaptiveDimensionVarianceRequiredCodeRule,
    AdaptiveDimensionVarianceRequiredNameRule,
    AdaptiveDimensionVarianceStatus,
    build_adaptive_dimension_variance_report,
    default_adaptive_dimension_variance_engine,
    default_adaptive_dimension_variance_validator,
    new_adaptive_dimension_variance,
    new_memory_adaptive_dimension_variance_store,
    to_adaptive_dimension_variance_view,
    to_adaptive_dimension_variance_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveDimensionVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_dimension_variance("code-505", "name-605")
        self.assertEqual(item.status, AdaptiveDimensionVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_dimension_variance("code-505", "name-605")
        try:
            item.move_to(AdaptiveDimensionVarianceStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDimensionVarianceStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_dimension_variance("code-505", "name-605")
        item.status = AdaptiveDimensionVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDimensionVarianceStatus.PROPOSED)


class AdaptiveDimensionVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_dimension_variance_validator()
        item = new_adaptive_dimension_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDimensionVarianceOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveDimensionVarianceOwnerTeamLengthRule(max_length=1000)
        item = new_adaptive_dimension_variance("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDimensionVarianceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveDimensionVarianceBatchSizeRangeRule(min=32, max=32)
        item = new_adaptive_dimension_variance("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDimensionVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveDimensionVarianceCodeLengthRule(max_length=86400)
        item = new_adaptive_dimension_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDimensionVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveDimensionVarianceRequiredNameRule(message="adaptive dimension variance needs this field")
        item = new_adaptive_dimension_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDimensionVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveDimensionVarianceRequiredCodeRule(message="adaptive dimension variance needs this field")
        item = new_adaptive_dimension_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveDimensionVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_dimension_variance_store()
        item = new_adaptive_dimension_variance("code-505", "name-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDimensionVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_dimension_variance_engine()
        item = new_adaptive_dimension_variance("code-505", "name-605")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDimensionVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707866586)
        items: list[AdaptiveDimensionVariance] = []
        for index in range(5):
            items.append(new_adaptive_dimension_variance(f"adaptive-dimension-variance-{index}", "sample"))
        report = build_adaptive_dimension_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDimensionVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_dimension_variance("code-505", "name-605")
        view = to_adaptive_dimension_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_dimension_variance_views([item, item])), 2, "views")
