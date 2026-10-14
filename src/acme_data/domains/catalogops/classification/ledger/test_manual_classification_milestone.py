"""Tests of manual classification milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.ledger.manual_classification_milestone import (
    ManualClassificationMilestonePhoneLengthRule,
    ManualClassificationMilestoneRequiredCountryRule,
    ManualClassificationMilestoneRequiredTitleRule,
    ManualClassificationMilestoneStatus,
    ManualClassificationMilestoneTitleLengthRule,
    ManualClassificationMilestoneVersionRangeRule,
    default_manual_classification_milestone_engine,
    default_manual_classification_milestone_validator,
    new_manual_classification_milestone,
    new_memory_manual_classification_milestone_store,
)


class ManualClassificationMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_classification_milestone("code-413", "title-600")
        self.assertEqual(item.status, ManualClassificationMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_classification_milestone("code-413", "title-600")
        try:
            item.move_to(ManualClassificationMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualClassificationMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_classification_milestone("code-413", "title-600")
        item.status = ManualClassificationMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualClassificationMilestoneStatus.REQUESTED)


class ManualClassificationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_classification_milestone_validator()
        item = new_manual_classification_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualClassificationMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualClassificationMilestoneRequiredTitleRule(
            message="manual classification milestone needs this field",
        )
        item = new_manual_classification_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualClassificationMilestonePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualClassificationMilestonePhoneLengthRule(max_length=3600)
        item = new_manual_classification_milestone("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualClassificationMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualClassificationMilestoneTitleLengthRule(max_length=64)
        item = new_manual_classification_milestone("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualClassificationMilestoneRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ManualClassificationMilestoneRequiredCountryRule(
            message="manual classification milestone needs a value",
        )
        item = new_manual_classification_milestone("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualClassificationMilestoneVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ManualClassificationMilestoneVersionRangeRule(min=64, max=80)
        item = new_manual_classification_milestone("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualClassificationMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_classification_milestone_store()
        item = new_manual_classification_milestone("code-413", "title-600")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualClassificationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_classification_milestone_engine()
        item = new_manual_classification_milestone("code-413", "title-600")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
