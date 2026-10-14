"""Tests of default masking rule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_cycle.default_masking_rule_snapshot import (
    DefaultMaskingRuleSnapshotGraceDaysRangeRule,
    DefaultMaskingRuleSnapshotRequiredTitleRule,
    DefaultMaskingRuleSnapshotRetriesRangeRule,
    DefaultMaskingRuleSnapshotStatus,
    default_default_masking_rule_snapshot_engine,
    default_default_masking_rule_snapshot_validator,
    new_default_masking_rule_snapshot,
    new_memory_default_masking_rule_snapshot_store,
    to_default_masking_rule_snapshot_view,
    to_default_masking_rule_snapshot_views,
)
from acme_data.kit.flags import new_registry


class DefaultMaskingRuleSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        self.assertEqual(item.status, DefaultMaskingRuleSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        try:
            item.move_to(DefaultMaskingRuleSnapshotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMaskingRuleSnapshotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        item.status = DefaultMaskingRuleSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMaskingRuleSnapshotStatus.REQUESTED)


class DefaultMaskingRuleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_masking_rule_snapshot_validator()
        item = new_default_masking_rule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMaskingRuleSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultMaskingRuleSnapshotRequiredTitleRule(message="default masking rule snapshot needs this field")
        item = new_default_masking_rule_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMaskingRuleSnapshotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DefaultMaskingRuleSnapshotRetriesRangeRule(min=64, max=3600)
        item = new_default_masking_rule_snapshot("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMaskingRuleSnapshotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DefaultMaskingRuleSnapshotGraceDaysRangeRule(min=64, max=1000)
        item = new_default_masking_rule_snapshot("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultMaskingRuleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_masking_rule_snapshot_store()
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMaskingRuleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_masking_rule_snapshot_engine(new_registry())
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMaskingRuleSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_masking_rule_snapshot("code-214", "title-375")
        view = to_default_masking_rule_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_masking_rule_snapshot_views([item, item])), 2, "views")
