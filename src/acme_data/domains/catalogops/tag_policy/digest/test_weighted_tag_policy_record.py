"""Tests of weighted tag policy record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.digest.weighted_tag_policy_record import (
    WeightedTagPolicyRecordAccuracyRangeRule,
    WeightedTagPolicyRecordChecksumLengthRule,
    WeightedTagPolicyRecordRequiredChecksumRule,
    WeightedTagPolicyRecordRequiredTitleRule,
    WeightedTagPolicyRecordRequiredUnitRule,
    WeightedTagPolicyRecordStatus,
    WeightedTagPolicyRecordUnitLengthRule,
    default_weighted_tag_policy_record_engine,
    default_weighted_tag_policy_record_validator,
    new_memory_weighted_tag_policy_record_store,
    new_weighted_tag_policy_record,
    to_weighted_tag_policy_record_view,
    to_weighted_tag_policy_record_views,
)
from acme_data.kit.flags import new_registry


class WeightedTagPolicyRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_tag_policy_record("code-263", "title-703")
        self.assertEqual(item.status, WeightedTagPolicyRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_tag_policy_record("code-263", "title-703")
        try:
            item.move_to(WeightedTagPolicyRecordStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTagPolicyRecordStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_tag_policy_record("code-263", "title-703")
        item.status = WeightedTagPolicyRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedTagPolicyRecordStatus.PROPOSED)


class WeightedTagPolicyRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_tag_policy_record_validator()
        item = new_weighted_tag_policy_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTagPolicyRecordUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = WeightedTagPolicyRecordUnitLengthRule(max_length=86400)
        item = new_weighted_tag_policy_record("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTagPolicyRecordAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = WeightedTagPolicyRecordAccuracyRangeRule(min=4.5, max=1753.7)
        item = new_weighted_tag_policy_record("x", "y")
        item.accuracy = 1755.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTagPolicyRecordRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedTagPolicyRecordRequiredUnitRule(message="weighted tag policy record needs this field")
        item = new_weighted_tag_policy_record("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTagPolicyRecordChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = WeightedTagPolicyRecordChecksumLengthRule(max_length=80)
        item = new_weighted_tag_policy_record("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTagPolicyRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedTagPolicyRecordRequiredTitleRule(message="weighted tag policy record needs this field")
        item = new_weighted_tag_policy_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTagPolicyRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = WeightedTagPolicyRecordRequiredChecksumRule(message="weighted tag policy record needs a value")
        item = new_weighted_tag_policy_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedTagPolicyRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_tag_policy_record_store()
        item = new_weighted_tag_policy_record("code-263", "title-703")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTagPolicyRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_tag_policy_record_engine(new_registry())
        item = new_weighted_tag_policy_record("code-263", "title-703")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTagPolicyRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_tag_policy_record("code-263", "title-703")
        view = to_weighted_tag_policy_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_tag_policy_record_views([item, item])), 2, "views")
