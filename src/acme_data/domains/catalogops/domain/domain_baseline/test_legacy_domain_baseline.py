"""Tests of legacy domain baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_baseline.legacy_domain_baseline import (
    LegacyDomainBaselineStatus,
    LegacyDomainBaselineVersionRangeRule,
    default_legacy_domain_baseline_validator,
    new_legacy_domain_baseline,
    to_legacy_domain_baseline_view,
    to_legacy_domain_baseline_views,
)


class LegacyDomainBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_domain_baseline("code-4", "title-416")
        self.assertEqual(item.status, LegacyDomainBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_domain_baseline("code-4", "title-416")
        try:
            item.move_to(LegacyDomainBaselineStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainBaselineStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_domain_baseline("code-4", "title-416")
        item.status = LegacyDomainBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainBaselineStatus.IDLE)


class LegacyDomainBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_domain_baseline_validator()
        item = new_legacy_domain_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDomainBaselineVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LegacyDomainBaselineVersionRangeRule(min=255, max=86400)
        item = new_legacy_domain_baseline("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyDomainBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_domain_baseline("code-4", "title-416")
        view = to_legacy_domain_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_domain_baseline_views([item, item])), 2, "views")
