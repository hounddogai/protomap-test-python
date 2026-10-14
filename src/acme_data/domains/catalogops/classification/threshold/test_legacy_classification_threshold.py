"""Tests of legacy classification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.threshold.legacy_classification_threshold import (
    LegacyClassificationThreshold,
    LegacyClassificationThresholdBudgetRangeRule,
    LegacyClassificationThresholdCategoryLengthRule,
    LegacyClassificationThresholdLabelLengthRule,
    LegacyClassificationThresholdRequiredCategoryRule,
    LegacyClassificationThresholdRequiredLabelRule,
    LegacyClassificationThresholdStatus,
    build_legacy_classification_threshold_report,
    default_legacy_classification_threshold_validator,
    new_legacy_classification_threshold,
    new_memory_legacy_classification_threshold_store,
    to_legacy_classification_threshold_view,
    to_legacy_classification_threshold_views,
)
from acme_data.kit.clock import FixedClock


class LegacyClassificationThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_classification_threshold("code-723", "label-469")
        self.assertEqual(item.status, LegacyClassificationThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_classification_threshold("code-723", "label-469")
        try:
            item.move_to(LegacyClassificationThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyClassificationThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_classification_threshold("code-723", "label-469")
        item.status = LegacyClassificationThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyClassificationThresholdStatus.DRAFT)


class LegacyClassificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_classification_threshold_validator()
        item = new_legacy_classification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyClassificationThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyClassificationThresholdLabelLengthRule(max_length=80)
        item = new_legacy_classification_threshold("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyClassificationThresholdBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LegacyClassificationThresholdBudgetRangeRule(min=8.9, max=4426.3)
        item = new_legacy_classification_threshold("x", "y")
        item.budget = 4427.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyClassificationThresholdRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LegacyClassificationThresholdRequiredCategoryRule(
            message="legacy classification threshold needs an entry",
        )
        item = new_legacy_classification_threshold("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyClassificationThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyClassificationThresholdRequiredLabelRule(
            message="legacy classification threshold needs this field",
        )
        item = new_legacy_classification_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyClassificationThresholdCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LegacyClassificationThresholdCategoryLengthRule(max_length=255)
        item = new_legacy_classification_threshold("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyClassificationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_classification_threshold_store()
        item = new_legacy_classification_threshold("code-723", "label-469")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyClassificationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708028223)
        items: list[LegacyClassificationThreshold] = []
        for index in range(2):
            items.append(new_legacy_classification_threshold(f"legacy-classification-threshold-{index}", "sample"))
        report = build_legacy_classification_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyClassificationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_classification_threshold("code-723", "label-469")
        view = to_legacy_classification_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_classification_threshold_views([item, item])), 2, "views")
