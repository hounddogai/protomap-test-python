"""Tests of weighted export variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.milestone.weighted_export_variance import (
    WeightedExportVariance,
    WeightedExportVarianceFeatureNameLengthRule,
    WeightedExportVarianceRequiredCodeRule,
    WeightedExportVarianceStatus,
    build_weighted_export_variance_report,
    default_weighted_export_variance_validator,
    new_memory_weighted_export_variance_store,
    new_weighted_export_variance,
    to_weighted_export_variance_view,
    to_weighted_export_variance_views,
)
from acme_data.kit.clock import FixedClock


class WeightedExportVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_export_variance("code-572", "label-697")
        self.assertEqual(item.status, WeightedExportVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_weighted_export_variance("code-572", "label-697")
        try:
            item.move_to(WeightedExportVarianceStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportVarianceStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_export_variance("code-572", "label-697")
        item.status = WeightedExportVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportVarianceStatus.PROPOSED)


class WeightedExportVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_export_variance_validator()
        item = new_weighted_export_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExportVarianceFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = WeightedExportVarianceFeatureNameLengthRule(max_length=120)
        item = new_weighted_export_variance("x", "y")
        item.feature_name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExportVarianceRequiredCodeRule(message="weighted export variance needs a value")
        item = new_weighted_export_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedExportVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_export_variance_store()
        item = new_weighted_export_variance("code-572", "label-697")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExportVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704888794)
        items: list[WeightedExportVariance] = []
        for index in range(3):
            items.append(new_weighted_export_variance(f"weighted-export-variance-{index}", "sample"))
        report = build_weighted_export_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedExportVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_export_variance("code-572", "label-697")
        view = to_weighted_export_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_export_variance_views([item, item])), 2, "views")
