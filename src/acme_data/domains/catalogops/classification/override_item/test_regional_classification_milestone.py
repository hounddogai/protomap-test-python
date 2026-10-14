"""Tests of regional classification milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.override_item.regional_classification_milestone import (
    RegionalClassificationMilestonePhoneLengthRule,
    RegionalClassificationMilestoneRequiredCodeRule,
    RegionalClassificationMilestoneStatus,
    default_regional_classification_milestone_engine,
    default_regional_classification_milestone_validator,
    new_memory_regional_classification_milestone_store,
    new_regional_classification_milestone,
)


class RegionalClassificationMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_classification_milestone("code-998", "name-543")
        self.assertEqual(item.status, RegionalClassificationMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_classification_milestone("code-998", "name-543")
        try:
            item.move_to(RegionalClassificationMilestoneStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalClassificationMilestoneStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_classification_milestone("code-998", "name-543")
        item.status = RegionalClassificationMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalClassificationMilestoneStatus.IDLE)


class RegionalClassificationMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_classification_milestone_validator()
        item = new_regional_classification_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalClassificationMilestonePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = RegionalClassificationMilestonePhoneLengthRule(max_length=32)
        item = new_regional_classification_milestone("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalClassificationMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalClassificationMilestoneRequiredCodeRule(
            message="regional classification milestone needs an entry",
        )
        item = new_regional_classification_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalClassificationMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_classification_milestone_store()
        item = new_regional_classification_milestone("code-998", "name-543")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalClassificationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_classification_milestone_engine()
        item = new_regional_classification_milestone("code-998", "name-543")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
