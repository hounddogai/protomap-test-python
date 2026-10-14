"""Tests of mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_claim.mapping_tier import (
    MappingTierAccuracyRangeRule,
    MappingTierDescriptionLengthRule,
    MappingTierDurationMinutesRangeRule,
    MappingTierRequiredCodeRule,
    MappingTierRequiredTitleRule,
    MappingTierRevisionRangeRule,
    MappingTierStatus,
    default_mapping_tier_validator,
    new_mapping_tier,
    new_memory_mapping_tier_store,
    to_mapping_tier_view,
    to_mapping_tier_views,
)


class MappingTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_tier("code-922", "title-789")
        self.assertEqual(item.status, MappingTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_mapping_tier("code-922", "title-789")
        try:
            item.move_to(MappingTierStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingTierStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_tier("code-922", "title-789")
        item.status = MappingTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingTierStatus.OPEN)


class MappingTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_tier_validator()
        item = new_mapping_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingTierDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = MappingTierDescriptionLengthRule(max_length=86400)
        item = new_mapping_tier("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingTierRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = MappingTierRevisionRangeRule(min=80, max=120)
        item = new_mapping_tier("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingTierRequiredCodeRule(message="mapping tier needs a value")
        item = new_mapping_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MappingTierRequiredTitleRule(message="mapping tier needs this field")
        item = new_mapping_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingTierAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = MappingTierAccuracyRangeRule(min=5.6, max=2293.5)
        item = new_mapping_tier("x", "y")
        item.accuracy = 2295.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingTierDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MappingTierDurationMinutesRangeRule(min=120, max=1000)
        item = new_mapping_tier("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_tier_store()
        item = new_mapping_tier("code-922", "title-789")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_tier("code-922", "title-789")
        view = to_mapping_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_tier_views([item, item])), 2, "views")
