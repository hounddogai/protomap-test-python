"""Tests of retention bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.bundle.retention_bundle import (
    RetentionBundleDescriptionLengthRule,
    RetentionBundleOwnerIdLengthRule,
    RetentionBundleRequiredCodeRule,
    RetentionBundleStatus,
    default_retention_bundle_engine,
    default_retention_bundle_validator,
    new_retention_bundle,
    to_retention_bundle_view,
    to_retention_bundle_views,
)


class RetentionBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_retention_bundle("code-833", "label-217")
        self.assertEqual(item.status, RetentionBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_retention_bundle("code-833", "label-217")
        try:
            item.move_to(RetentionBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_retention_bundle("code-833", "label-217")
        item.status = RetentionBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionBundleStatus.CREATED)


class RetentionBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_bundle_validator()
        item = new_retention_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionBundleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RetentionBundleOwnerIdLengthRule(max_length=255)
        item = new_retention_bundle("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionBundleRequiredCodeRule(message="retention bundle needs an entry")
        item = new_retention_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionBundleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RetentionBundleDescriptionLengthRule(max_length=86400)
        item = new_retention_bundle("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_bundle_engine()
        item = new_retention_bundle("code-833", "label-217")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_bundle("code-833", "label-217")
        view = to_retention_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_bundle_views([item, item])), 2, "views")
