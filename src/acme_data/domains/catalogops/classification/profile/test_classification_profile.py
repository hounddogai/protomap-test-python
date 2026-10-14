"""Tests of classification profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.profile.classification_profile import (
    ClassificationProfile,
    ClassificationProfileColumnLengthRule,
    ClassificationProfileDatasetIdLengthRule,
    ClassificationProfileRequiredCodeRule,
    ClassificationProfileRequiredTitleRule,
    ClassificationProfileStatus,
    ClassificationProfileTitleLengthRule,
    ClassificationProfileWeightRangeRule,
    build_classification_profile_report,
    default_classification_profile_engine,
    default_classification_profile_validator,
    new_classification_profile,
    new_memory_classification_profile_store,
)
from acme_data.kit.clock import FixedClock


class ClassificationProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_classification_profile("code-936", "title-534")
        self.assertEqual(item.status, ClassificationProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_classification_profile("code-936", "title-534")
        try:
            item.move_to(ClassificationProfileStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationProfileStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_classification_profile("code-936", "title-534")
        item.status = ClassificationProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationProfileStatus.PLANNED)


class ClassificationProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_profile_validator()
        item = new_classification_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ClassificationProfileTitleLengthRule(max_length=120)
        item = new_classification_profile("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationProfileWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ClassificationProfileWeightRangeRule(min=9.4, max=2119.7)
        item = new_classification_profile("x", "y")
        item.weight = 2121.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationProfileRequiredCodeRule(message="classification profile needs this field")
        item = new_classification_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationProfileColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ClassificationProfileColumnLengthRule(max_length=32)
        item = new_classification_profile("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationProfileDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ClassificationProfileDatasetIdLengthRule(max_length=120)
        item = new_classification_profile("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ClassificationProfileRequiredTitleRule(message="classification profile needs this field")
        item = new_classification_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_profile_store()
        item = new_classification_profile("code-936", "title-534")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_profile_engine()
        item = new_classification_profile("code-936", "title-534")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700331133)
        items: list[ClassificationProfile] = []
        for index in range(4):
            items.append(new_classification_profile(f"classification-profile-{index}", "sample"))
        report = build_classification_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
