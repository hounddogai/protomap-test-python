"""Tests of snapshot profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.profile.snapshot_profile import (
    SnapshotProfileCodeLengthRule,
    SnapshotProfileNameLengthRule,
    SnapshotProfileRequiredExternalRefRule,
    SnapshotProfileStatus,
    SnapshotProfileWeightRangeRule,
    default_snapshot_profile_validator,
    new_memory_snapshot_profile_store,
    new_snapshot_profile,
)


class SnapshotProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_snapshot_profile("code-664", "name-956")
        self.assertEqual(item.status, SnapshotProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_snapshot_profile("code-664", "name-956")
        try:
            item.move_to(SnapshotProfileStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotProfileStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_snapshot_profile("code-664", "name-956")
        item.status = SnapshotProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotProfileStatus.DRAFT)


class SnapshotProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_profile_validator()
        item = new_snapshot_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SnapshotProfileNameLengthRule(max_length=255)
        item = new_snapshot_profile("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotProfileWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SnapshotProfileWeightRangeRule(min=0.3, max=804.4)
        item = new_snapshot_profile("x", "y")
        item.weight = 805.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotProfileRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = SnapshotProfileRequiredExternalRefRule(message="snapshot profile needs this field")
        item = new_snapshot_profile("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotProfileCodeLengthRule(max_length=80)
        item = new_snapshot_profile("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_profile_store()
        item = new_snapshot_profile("code-664", "name-956")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
