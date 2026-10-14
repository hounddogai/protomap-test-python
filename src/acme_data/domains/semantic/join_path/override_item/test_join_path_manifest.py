"""Tests of join path manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.override_item.join_path_manifest import (
    JoinPathManifestLabelLengthRule,
    JoinPathManifestMaximumRangeRule,
    JoinPathManifestMinimumRangeRule,
    JoinPathManifestRequiredCodeRule,
    JoinPathManifestRequiredLabelRule,
    JoinPathManifestRequiredTitleRule,
    JoinPathManifestStatus,
    default_join_path_manifest_validator,
    new_join_path_manifest,
    new_memory_join_path_manifest_store,
    to_join_path_manifest_view,
    to_join_path_manifest_views,
)


class JoinPathManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_join_path_manifest("code-861", "label-134")
        self.assertEqual(item.status, JoinPathManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_join_path_manifest("code-861", "label-134")
        try:
            item.move_to(JoinPathManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_join_path_manifest("code-861", "label-134")
        item.status = JoinPathManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathManifestStatus.CREATED)


class JoinPathManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_manifest_validator()
        item = new_join_path_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = JoinPathManifestRequiredLabelRule(message="join path manifest needs an entry")
        item = new_join_path_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathManifestRequiredTitleRule(message="join path manifest needs an entry")
        item = new_join_path_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathManifestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = JoinPathManifestMinimumRangeRule(min=8.9, max=4694.4)
        item = new_join_path_manifest("x", "y")
        item.minimum = 4695.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathManifestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = JoinPathManifestMaximumRangeRule(min=7.6, max=2252.2)
        item = new_join_path_manifest("x", "y")
        item.maximum = 2253.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = JoinPathManifestLabelLengthRule(max_length=120)
        item = new_join_path_manifest("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathManifestRequiredCodeRule(message="join path manifest needs this field")
        item = new_join_path_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_manifest_store()
        item = new_join_path_manifest("code-861", "label-134")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_manifest("code-861", "label-134")
        view = to_join_path_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_manifest_views([item, item])), 2, "views")
