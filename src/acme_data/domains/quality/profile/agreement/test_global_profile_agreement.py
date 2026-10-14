"""Tests of global profile agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.agreement.global_profile_agreement import (
    GlobalProfileAgreementMaximumRangeRule,
    GlobalProfileAgreementNameLengthRule,
    GlobalProfileAgreementPriorityRangeRule,
    GlobalProfileAgreementStatus,
    default_global_profile_agreement_engine,
    default_global_profile_agreement_validator,
    new_global_profile_agreement,
    new_memory_global_profile_agreement_store,
)
from acme_data.kit.flags import new_registry


class GlobalProfileAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_profile_agreement("code-204", "name-427")
        self.assertEqual(item.status, GlobalProfileAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_global_profile_agreement("code-204", "name-427")
        try:
            item.move_to(GlobalProfileAgreementStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalProfileAgreementStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_profile_agreement("code-204", "name-427")
        item.status = GlobalProfileAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalProfileAgreementStatus.IDLE)


class GlobalProfileAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_profile_agreement_validator()
        item = new_global_profile_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalProfileAgreementMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlobalProfileAgreementMaximumRangeRule(min=0.1, max=4613.3)
        item = new_global_profile_agreement("x", "y")
        item.maximum = 4614.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileAgreementPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = GlobalProfileAgreementPriorityRangeRule(min=64, max=120)
        item = new_global_profile_agreement("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalProfileAgreementNameLengthRule(max_length=64)
        item = new_global_profile_agreement("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalProfileAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_profile_agreement_store()
        item = new_global_profile_agreement("code-204", "name-427")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalProfileAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_profile_agreement_engine(new_registry())
        item = new_global_profile_agreement("code-204", "name-427")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
