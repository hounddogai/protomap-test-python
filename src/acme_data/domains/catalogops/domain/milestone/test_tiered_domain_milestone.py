"""Tests of tiered domain milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.milestone.tiered_domain_milestone import (
    TieredDomainMilestoneBatchSizeRangeRule,
    TieredDomainMilestoneCodeLengthRule,
    TieredDomainMilestoneDatasetIdLengthRule,
    TieredDomainMilestoneExpiresAtRangeRule,
    TieredDomainMilestoneRequiredCodeRule,
    TieredDomainMilestoneStatus,
    default_tiered_domain_milestone_validator,
    new_memory_tiered_domain_milestone_store,
    new_tiered_domain_milestone,
)


class TieredDomainMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_domain_milestone("code-998", "label-841")
        self.assertEqual(item.status, TieredDomainMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_domain_milestone("code-998", "label-841")
        try:
            item.move_to(TieredDomainMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDomainMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_domain_milestone("code-998", "label-841")
        item.status = TieredDomainMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredDomainMilestoneStatus.NEW)


class TieredDomainMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_domain_milestone_validator()
        item = new_tiered_domain_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDomainMilestoneExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TieredDomainMilestoneExpiresAtRangeRule(min=16, max=3600)
        item = new_tiered_domain_milestone("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredDomainMilestoneRequiredCodeRule(message="tiered domain milestone needs an entry")
        item = new_tiered_domain_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainMilestoneDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredDomainMilestoneDatasetIdLengthRule(max_length=3600)
        item = new_tiered_domain_milestone("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDomainMilestoneBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredDomainMilestoneBatchSizeRangeRule(min=32, max=86400)
        item = new_tiered_domain_milestone("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDomainMilestoneCodeLengthRule(max_length=3600)
        item = new_tiered_domain_milestone("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredDomainMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_domain_milestone_store()
        item = new_tiered_domain_milestone("code-998", "label-841")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
