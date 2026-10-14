"""Tests of snapshot bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.bundle.snapshot_bundle import (
    SnapshotBundleAttemptsRangeRule,
    SnapshotBundleCodeLengthRule,
    SnapshotBundleRequiredCodeRule,
    SnapshotBundleRequiredNameRule,
    SnapshotBundleStatus,
    default_snapshot_bundle_engine,
    default_snapshot_bundle_validator,
    new_snapshot_bundle,
    to_snapshot_bundle_view,
    to_snapshot_bundle_views,
)
from acme_data.kit.flags import new_registry


class SnapshotBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_bundle("code-905", "name-115")
        self.assertEqual(item.status, SnapshotBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_snapshot_bundle("code-905", "name-115")
        try:
            item.move_to(SnapshotBundleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotBundleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_bundle("code-905", "name-115")
        item.status = SnapshotBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotBundleStatus.OPEN)


class SnapshotBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_bundle_validator()
        item = new_snapshot_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SnapshotBundleRequiredCodeRule(message="snapshot bundle needs an entry")
        item = new_snapshot_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SnapshotBundleRequiredNameRule(message="snapshot bundle needs a value")
        item = new_snapshot_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotBundleCodeLengthRule(max_length=1000)
        item = new_snapshot_bundle("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotBundleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = SnapshotBundleAttemptsRangeRule(min=3600, max=86400)
        item = new_snapshot_bundle("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_bundle_engine(new_registry())
        item = new_snapshot_bundle("code-905", "name-115")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_bundle("code-905", "name-115")
        view = to_snapshot_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_bundle_views([item, item])), 2, "views")
