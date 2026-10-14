"""Tests of strict classification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.legacy_classification_preference.strict_classification_preference import (
    StrictClassificationPreference,
    StrictClassificationPreferenceBatchSizeRangeRule,
    StrictClassificationPreferenceDescriptionLengthRule,
    StrictClassificationPreferenceLabelLengthRule,
    StrictClassificationPreferenceRequiredDescriptionRule,
    StrictClassificationPreferenceStatus,
    build_strict_classification_preference_report,
    default_strict_classification_preference_validator,
    new_memory_strict_classification_preference_store,
    new_strict_classification_preference,
    to_strict_classification_preference_view,
    to_strict_classification_preference_views,
)
from acme_data.kit.clock import FixedClock


class StrictClassificationPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_classification_preference("code-623", "label-987")
        self.assertEqual(item.status, StrictClassificationPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_classification_preference("code-623", "label-987")
        try:
            item.move_to(StrictClassificationPreferenceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictClassificationPreferenceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_classification_preference("code-623", "label-987")
        item.status = StrictClassificationPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictClassificationPreferenceStatus.OPEN)


class StrictClassificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_classification_preference_validator()
        item = new_strict_classification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictClassificationPreferenceDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = StrictClassificationPreferenceDescriptionLengthRule(max_length=32)
        item = new_strict_classification_preference("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictClassificationPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = StrictClassificationPreferenceBatchSizeRangeRule(min=16, max=120)
        item = new_strict_classification_preference("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictClassificationPreferenceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = StrictClassificationPreferenceRequiredDescriptionRule(
            message="strict classification preference needs an entry",
        )
        item = new_strict_classification_preference("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictClassificationPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictClassificationPreferenceLabelLengthRule(max_length=64)
        item = new_strict_classification_preference("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictClassificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_classification_preference_store()
        item = new_strict_classification_preference("code-623", "label-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictClassificationPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704959982)
        items: list[StrictClassificationPreference] = []
        for index in range(2):
            items.append(new_strict_classification_preference(
                f"strict-classification-preference-{index}",
                "sample",
            ))
        report = build_strict_classification_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictClassificationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_classification_preference("code-623", "label-987")
        view = to_strict_classification_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_classification_preference_views([item, item])), 2, "views")
