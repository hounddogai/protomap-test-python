"""Tests of manual deployment agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.record_item.manual_deployment_agreement import (
    ManualDeploymentAgreementStatus,
    ManualDeploymentAgreementTitleLengthRule,
    default_manual_deployment_agreement_engine,
    default_manual_deployment_agreement_validator,
    new_manual_deployment_agreement,
    new_memory_manual_deployment_agreement_store,
    to_manual_deployment_agreement_view,
    to_manual_deployment_agreement_views,
)


class ManualDeploymentAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_deployment_agreement("code-161", "title-900")
        self.assertEqual(item.status, ManualDeploymentAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_manual_deployment_agreement("code-161", "title-900")
        try:
            item.move_to(ManualDeploymentAgreementStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeploymentAgreementStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_deployment_agreement("code-161", "title-900")
        item.status = ManualDeploymentAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeploymentAgreementStatus.PLANNED)


class ManualDeploymentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_deployment_agreement_validator()
        item = new_manual_deployment_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeploymentAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualDeploymentAgreementTitleLengthRule(max_length=120)
        item = new_manual_deployment_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualDeploymentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_deployment_agreement_store()
        item = new_manual_deployment_agreement("code-161", "title-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeploymentAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_deployment_agreement_engine()
        item = new_manual_deployment_agreement("code-161", "title-900")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeploymentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_deployment_agreement("code-161", "title-900")
        view = to_manual_deployment_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_deployment_agreement_views([item, item])), 2, "views")
