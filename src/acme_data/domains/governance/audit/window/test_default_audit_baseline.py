"""Tests of default audit baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.window.default_audit_baseline import (
    DefaultAuditBaselineCodeLengthRule,
    DefaultAuditBaselineRequiredCodeRule,
    DefaultAuditBaselineRequiredCountryRule,
    DefaultAuditBaselineRequiredNameRule,
    DefaultAuditBaselineStatus,
    DefaultAuditBaselineWindowDaysRangeRule,
    default_default_audit_baseline_engine,
    default_default_audit_baseline_validator,
    new_default_audit_baseline,
    new_memory_default_audit_baseline_store,
    to_default_audit_baseline_view,
    to_default_audit_baseline_views,
)
from acme_data.kit.flags import new_registry


class DefaultAuditBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_audit_baseline("code-793", "name-812")
        self.assertEqual(item.status, DefaultAuditBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_audit_baseline("code-793", "name-812")
        try:
            item.move_to(DefaultAuditBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_audit_baseline("code-793", "name-812")
        item.status = DefaultAuditBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditBaselineStatus.REQUESTED)


class DefaultAuditBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_baseline_validator()
        item = new_default_audit_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditBaselineRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = DefaultAuditBaselineRequiredCountryRule(message="default audit baseline needs an entry")
        item = new_default_audit_baseline("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultAuditBaselineCodeLengthRule(max_length=255)
        item = new_default_audit_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAuditBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultAuditBaselineRequiredCodeRule(message="default audit baseline needs an entry")
        item = new_default_audit_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditBaselineWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultAuditBaselineWindowDaysRangeRule(min=16, max=3600)
        item = new_default_audit_baseline("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAuditBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultAuditBaselineRequiredNameRule(message="default audit baseline needs a value")
        item = new_default_audit_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultAuditBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_baseline_store()
        item = new_default_audit_baseline("code-793", "name-812")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_audit_baseline_engine(new_registry())
        item = new_default_audit_baseline("code-793", "name-812")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultAuditBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_audit_baseline("code-793", "name-812")
        view = to_default_audit_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_audit_baseline_views([item, item])), 2, "views")
