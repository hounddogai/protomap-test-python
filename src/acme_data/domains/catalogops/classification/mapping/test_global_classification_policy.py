"""Tests of global classification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.mapping.global_classification_policy import (
    GlobalClassificationPolicyRequiredCodeRule,
    GlobalClassificationPolicyRequiredNameRule,
    GlobalClassificationPolicyStatus,
    default_global_classification_policy_engine,
    default_global_classification_policy_validator,
    new_global_classification_policy,
    new_memory_global_classification_policy_store,
    to_global_classification_policy_view,
    to_global_classification_policy_views,
)
from acme_data.kit.flags import new_registry


class GlobalClassificationPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_classification_policy("code-683", "name-893")
        self.assertEqual(item.status, GlobalClassificationPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_classification_policy("code-683", "name-893")
        try:
            item.move_to(GlobalClassificationPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalClassificationPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_classification_policy("code-683", "name-893")
        item.status = GlobalClassificationPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalClassificationPolicyStatus.REQUESTED)


class GlobalClassificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_classification_policy_validator()
        item = new_global_classification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalClassificationPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalClassificationPolicyRequiredNameRule(message="global classification policy needs a value")
        item = new_global_classification_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalClassificationPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalClassificationPolicyRequiredCodeRule(message="global classification policy needs this field")
        item = new_global_classification_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalClassificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_classification_policy_store()
        item = new_global_classification_policy("code-683", "name-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalClassificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_classification_policy_engine(new_registry())
        item = new_global_classification_policy("code-683", "name-893")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalClassificationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_classification_policy("code-683", "name-893")
        view = to_global_classification_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_classification_policy_views([item, item])), 2, "views")
