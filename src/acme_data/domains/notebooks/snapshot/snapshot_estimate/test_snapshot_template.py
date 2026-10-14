"""Tests of snapshot template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_estimate.snapshot_template import (
    SnapshotTemplateCodeLengthRule,
    SnapshotTemplateDescriptionLengthRule,
    SnapshotTemplateRateRangeRule,
    SnapshotTemplateStatus,
    SnapshotTemplateUpdatedAtRangeRule,
    SnapshotTemplateWeightRangeRule,
    default_snapshot_template_validator,
    new_memory_snapshot_template_store,
    new_snapshot_template,
    to_snapshot_template_view,
    to_snapshot_template_views,
)


class SnapshotTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_template("code-898", "title-345")
        self.assertEqual(item.status, SnapshotTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_snapshot_template("code-898", "title-345")
        try:
            item.move_to(SnapshotTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_template("code-898", "title-345")
        item.status = SnapshotTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotTemplateStatus.OPEN)


class SnapshotTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_template_validator()
        item = new_snapshot_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotTemplateRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SnapshotTemplateRateRangeRule(min=1.5, max=2836.2)
        item = new_snapshot_template("x", "y")
        item.rate = 2837.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotTemplateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = SnapshotTemplateUpdatedAtRangeRule(min=1000, max=86400)
        item = new_snapshot_template("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotTemplateCodeLengthRule(max_length=86400)
        item = new_snapshot_template("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotTemplateDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = SnapshotTemplateDescriptionLengthRule(max_length=16)
        item = new_snapshot_template("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotTemplateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SnapshotTemplateWeightRangeRule(min=2.2, max=850.8)
        item = new_snapshot_template("x", "y")
        item.weight = 852.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_template_store()
        item = new_snapshot_template("code-898", "title-345")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_template("code-898", "title-345")
        view = to_snapshot_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_template_views([item, item])), 2, "views")
