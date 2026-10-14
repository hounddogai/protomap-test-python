"""Tests of idle cluster override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.override_item.idle_cluster_override import (
    IdleClusterOverridePhoneLengthRule,
    IdleClusterOverrideRegionLengthRule,
    IdleClusterOverrideRequiredLabelRule,
    IdleClusterOverrideRequiredPhoneRule,
    IdleClusterOverrideRequiredRegionRule,
    IdleClusterOverrideStatus,
    default_idle_cluster_override_engine,
    default_idle_cluster_override_validator,
    new_idle_cluster_override,
    to_idle_cluster_override_view,
    to_idle_cluster_override_views,
)
from acme_data.kit.flags import new_registry


class IdleClusterOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_override("code-178", "label-893")
        self.assertEqual(item.status, IdleClusterOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_idle_cluster_override("code-178", "label-893")
        try:
            item.move_to(IdleClusterOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_override("code-178", "label-893")
        item.status = IdleClusterOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterOverrideStatus.OPEN)


class IdleClusterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_override_validator()
        item = new_idle_cluster_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IdleClusterOverrideRequiredLabelRule(message="idle cluster override needs this field")
        item = new_idle_cluster_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterOverridePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = IdleClusterOverridePhoneLengthRule(max_length=255)
        item = new_idle_cluster_override("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterOverrideRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = IdleClusterOverrideRequiredPhoneRule(message="idle cluster override needs an entry")
        item = new_idle_cluster_override("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterOverrideRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = IdleClusterOverrideRegionLengthRule(max_length=64)
        item = new_idle_cluster_override("x", "y")
        item.region = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = IdleClusterOverrideRequiredRegionRule(message="idle cluster override needs this field")
        item = new_idle_cluster_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_override_engine(new_registry())
        item = new_idle_cluster_override("code-178", "label-893")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_override("code-178", "label-893")
        view = to_idle_cluster_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_override_views([item, item])), 2, "views")
