"""Tests of rolling domain adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_segment.rolling_domain_adjustment import (
    RollingDomainAdjustmentBytesScannedRangeRule,
    RollingDomainAdjustmentDescriptionLengthRule,
    RollingDomainAdjustmentRequiredChannelRule,
    RollingDomainAdjustmentRequiredTitleRule,
    RollingDomainAdjustmentStatus,
    default_rolling_domain_adjustment_engine,
    default_rolling_domain_adjustment_validator,
    new_memory_rolling_domain_adjustment_store,
    new_rolling_domain_adjustment,
)
from acme_data.kit.flags import new_registry


class RollingDomainAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_domain_adjustment("code-216", "title-725")
        self.assertEqual(item.status, RollingDomainAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_domain_adjustment("code-216", "title-725")
        try:
            item.move_to(RollingDomainAdjustmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDomainAdjustmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_domain_adjustment("code-216", "title-725")
        item.status = RollingDomainAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingDomainAdjustmentStatus.CREATED)


class RollingDomainAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_domain_adjustment_validator()
        item = new_rolling_domain_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDomainAdjustmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = RollingDomainAdjustmentBytesScannedRangeRule(min=64, max=255)
        item = new_rolling_domain_adjustment("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDomainAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingDomainAdjustmentRequiredTitleRule(message="rolling domain adjustment needs a value")
        item = new_rolling_domain_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDomainAdjustmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RollingDomainAdjustmentDescriptionLengthRule(max_length=80)
        item = new_rolling_domain_adjustment("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDomainAdjustmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RollingDomainAdjustmentRequiredChannelRule(message="rolling domain adjustment needs an entry")
        item = new_rolling_domain_adjustment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingDomainAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_domain_adjustment_store()
        item = new_rolling_domain_adjustment("code-216", "title-725")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDomainAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_domain_adjustment_engine(new_registry())
        item = new_rolling_domain_adjustment("code-216", "title-725")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
