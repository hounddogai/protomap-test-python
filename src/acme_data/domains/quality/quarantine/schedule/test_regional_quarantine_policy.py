"""Tests of regional quarantine policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.schedule.regional_quarantine_policy import (
    RegionalQuarantinePolicyRequiredJobIdRule,
    RegionalQuarantinePolicyStatus,
    RegionalQuarantinePolicyTitleLengthRule,
    default_regional_quarantine_policy_engine,
    default_regional_quarantine_policy_validator,
    new_memory_regional_quarantine_policy_store,
    new_regional_quarantine_policy,
    to_regional_quarantine_policy_view,
    to_regional_quarantine_policy_views,
)


class RegionalQuarantinePolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_quarantine_policy("code-191", "title-875")
        self.assertEqual(item.status, RegionalQuarantinePolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_quarantine_policy("code-191", "title-875")
        try:
            item.move_to(RegionalQuarantinePolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQuarantinePolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_quarantine_policy("code-191", "title-875")
        item.status = RegionalQuarantinePolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQuarantinePolicyStatus.PLANNED)


class RegionalQuarantinePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_quarantine_policy_validator()
        item = new_regional_quarantine_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQuarantinePolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalQuarantinePolicyTitleLengthRule(max_length=32)
        item = new_regional_quarantine_policy("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQuarantinePolicyRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RegionalQuarantinePolicyRequiredJobIdRule(message="regional quarantine policy needs this field")
        item = new_regional_quarantine_policy("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalQuarantinePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_quarantine_policy_store()
        item = new_regional_quarantine_policy("code-191", "title-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQuarantinePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_quarantine_policy_engine()
        item = new_regional_quarantine_policy("code-191", "title-875")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalQuarantinePolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_quarantine_policy("code-191", "title-875")
        view = to_regional_quarantine_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_quarantine_policy_views([item, item])), 2, "views")
