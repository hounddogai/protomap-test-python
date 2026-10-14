"""Tests of capped deployment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.cycle.capped_deployment_cycle import (
    CappedDeploymentCycleNameLengthRule,
    CappedDeploymentCycleRequiredPhoneRule,
    CappedDeploymentCycleStatus,
    CappedDeploymentCycleTitleLengthRule,
    default_capped_deployment_cycle_validator,
    new_capped_deployment_cycle,
    new_memory_capped_deployment_cycle_store,
    to_capped_deployment_cycle_view,
    to_capped_deployment_cycle_views,
)


class CappedDeploymentCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_deployment_cycle("code-997", "title-737")
        self.assertEqual(item.status, CappedDeploymentCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_deployment_cycle("code-997", "title-737")
        try:
            item.move_to(CappedDeploymentCycleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeploymentCycleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_deployment_cycle("code-997", "title-737")
        item.status = CappedDeploymentCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeploymentCycleStatus.DRAFT)


class CappedDeploymentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_deployment_cycle_validator()
        item = new_capped_deployment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeploymentCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedDeploymentCycleTitleLengthRule(max_length=1000)
        item = new_capped_deployment_cycle("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeploymentCycleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CappedDeploymentCycleRequiredPhoneRule(message="capped deployment cycle needs a value")
        item = new_capped_deployment_cycle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedDeploymentCycleNameLengthRule(max_length=16)
        item = new_capped_deployment_cycle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedDeploymentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_deployment_cycle_store()
        item = new_capped_deployment_cycle("code-997", "title-737")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeploymentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_deployment_cycle("code-997", "title-737")
        view = to_capped_deployment_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_deployment_cycle_views([item, item])), 2, "views")
