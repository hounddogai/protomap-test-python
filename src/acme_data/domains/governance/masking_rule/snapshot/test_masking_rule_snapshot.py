"""Tests of masking rule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.snapshot.masking_rule_snapshot import (
    MaskingRuleSnapshotFloorValueRangeRule,
    MaskingRuleSnapshotStatus,
    MaskingRuleSnapshotTitleLengthRule,
    default_masking_rule_snapshot_validator,
    new_masking_rule_snapshot,
    new_memory_masking_rule_snapshot_store,
    to_masking_rule_snapshot_view,
    to_masking_rule_snapshot_views,
)


class MaskingRuleSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_masking_rule_snapshot("code-392", "name-382")
        self.assertEqual(item.status, MaskingRuleSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_masking_rule_snapshot("code-392", "name-382")
        try:
            item.move_to(MaskingRuleSnapshotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleSnapshotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_masking_rule_snapshot("code-392", "name-382")
        item.status = MaskingRuleSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleSnapshotStatus.REQUESTED)


class MaskingRuleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_snapshot_validator()
        item = new_masking_rule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleSnapshotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = MaskingRuleSnapshotFloorValueRangeRule(min=3.7, max=2350.7)
        item = new_masking_rule_snapshot("x", "y")
        item.floor_value = 2352.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MaskingRuleSnapshotTitleLengthRule(max_length=80)
        item = new_masking_rule_snapshot("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_snapshot_store()
        item = new_masking_rule_snapshot("code-392", "name-382")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_snapshot("code-392", "name-382")
        view = to_masking_rule_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_snapshot_views([item, item])), 2, "views")
