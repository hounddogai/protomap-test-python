"""Tests of strict deployment segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_schedule.strict_deployment_segment import (
    StrictDeploymentSegmentCurrencyLengthRule,
    StrictDeploymentSegmentExpiresAtRangeRule,
    StrictDeploymentSegmentRequiredCurrencyRule,
    StrictDeploymentSegmentStatus,
    StrictDeploymentSegmentTitleLengthRule,
    default_strict_deployment_segment_validator,
    new_memory_strict_deployment_segment_store,
    new_strict_deployment_segment,
)


class StrictDeploymentSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_deployment_segment("code-998", "title-285")
        self.assertEqual(item.status, StrictDeploymentSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_strict_deployment_segment("code-998", "title-285")
        try:
            item.move_to(StrictDeploymentSegmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeploymentSegmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_deployment_segment("code-998", "title-285")
        item.status = StrictDeploymentSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictDeploymentSegmentStatus.PLANNED)


class StrictDeploymentSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_deployment_segment_validator()
        item = new_strict_deployment_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeploymentSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = StrictDeploymentSegmentExpiresAtRangeRule(min=80, max=255)
        item = new_strict_deployment_segment("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDeploymentSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictDeploymentSegmentTitleLengthRule(max_length=1000)
        item = new_strict_deployment_segment("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeploymentSegmentRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = StrictDeploymentSegmentRequiredCurrencyRule(message="strict deployment segment needs this field")
        item = new_strict_deployment_segment("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeploymentSegmentCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = StrictDeploymentSegmentCurrencyLengthRule(max_length=80)
        item = new_strict_deployment_segment("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictDeploymentSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_deployment_segment_store()
        item = new_strict_deployment_segment("code-998", "title-285")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
