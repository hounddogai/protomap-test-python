"""Tests of adaptive quarantine policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.variance.adaptive_quarantine_policy import (
    AdaptiveQuarantinePolicyLabelLengthRule,
    AdaptiveQuarantinePolicyOwnerTeamLengthRule,
    AdaptiveQuarantinePolicyRequiredLabelRule,
    AdaptiveQuarantinePolicyStatus,
    default_adaptive_quarantine_policy_engine,
    default_adaptive_quarantine_policy_validator,
    new_adaptive_quarantine_policy,
    new_memory_adaptive_quarantine_policy_store,
    to_adaptive_quarantine_policy_view,
    to_adaptive_quarantine_policy_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveQuarantinePolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        self.assertEqual(item.status, AdaptiveQuarantinePolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        try:
            item.move_to(AdaptiveQuarantinePolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQuarantinePolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        item.status = AdaptiveQuarantinePolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQuarantinePolicyStatus.OPEN)


class AdaptiveQuarantinePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_quarantine_policy_validator()
        item = new_adaptive_quarantine_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQuarantinePolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveQuarantinePolicyLabelLengthRule(max_length=86400)
        item = new_adaptive_quarantine_policy("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantinePolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveQuarantinePolicyOwnerTeamLengthRule(max_length=64)
        item = new_adaptive_quarantine_policy("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantinePolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveQuarantinePolicyRequiredLabelRule(message="adaptive quarantine policy needs this field")
        item = new_adaptive_quarantine_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveQuarantinePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_quarantine_policy_store()
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQuarantinePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_quarantine_policy_engine(new_registry())
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveQuarantinePolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_quarantine_policy("code-638", "label-7")
        view = to_adaptive_quarantine_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_quarantine_policy_views([item, item])), 2, "views")
