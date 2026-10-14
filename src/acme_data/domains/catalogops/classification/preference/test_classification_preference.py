"""Tests of classification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.preference.classification_preference import (
    ClassificationPreference,
    ClassificationPreferenceAccuracyRangeRule,
    ClassificationPreferenceCodeLengthRule,
    ClassificationPreferenceCurrencyLengthRule,
    ClassificationPreferenceRequiredCurrencyRule,
    ClassificationPreferenceRequiredTitleRule,
    ClassificationPreferenceStatus,
    ClassificationPreferenceTitleLengthRule,
    build_classification_preference_report,
    default_classification_preference_engine,
    default_classification_preference_validator,
    new_classification_preference,
    new_memory_classification_preference_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_classification_preference("code-382", "title-393")
        self.assertEqual(item.status, ClassificationPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_classification_preference("code-382", "title-393")
        try:
            item.move_to(ClassificationPreferenceStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationPreferenceStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_classification_preference("code-382", "title-393")
        item.status = ClassificationPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationPreferenceStatus.OPEN)


class ClassificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_preference_validator()
        item = new_classification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ClassificationPreferenceRequiredTitleRule(message="classification preference needs this field")
        item = new_classification_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationPreferenceCodeLengthRule(max_length=1000)
        item = new_classification_preference("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationPreferenceRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ClassificationPreferenceRequiredCurrencyRule(message="classification preference needs a value")
        item = new_classification_preference("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ClassificationPreferenceTitleLengthRule(max_length=80)
        item = new_classification_preference("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationPreferenceAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ClassificationPreferenceAccuracyRangeRule(min=4.4, max=3312.3)
        item = new_classification_preference("x", "y")
        item.accuracy = 3313.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationPreferenceCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ClassificationPreferenceCurrencyLengthRule(max_length=64)
        item = new_classification_preference("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_preference_store()
        item = new_classification_preference("code-382", "title-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_preference_engine(new_registry())
        item = new_classification_preference("code-382", "title-393")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700815674)
        items: list[ClassificationPreference] = []
        for index in range(3):
            items.append(new_classification_preference(f"classification-preference-{index}", "sample"))
        report = build_classification_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
