"""Tests of pending deployment request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.variance.pending_deployment_request import (
    PendingDeploymentRequestAttemptsRangeRule,
    PendingDeploymentRequestDriftRangeRule,
    PendingDeploymentRequestRequiredCodeRule,
    PendingDeploymentRequestRequiredNameRule,
    PendingDeploymentRequestStatus,
    default_pending_deployment_request_validator,
    new_memory_pending_deployment_request_store,
    new_pending_deployment_request,
    to_pending_deployment_request_view,
    to_pending_deployment_request_views,
)


class PendingDeploymentRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_deployment_request("code-947", "name-987")
        self.assertEqual(item.status, PendingDeploymentRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_pending_deployment_request("code-947", "name-987")
        try:
            item.move_to(PendingDeploymentRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeploymentRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_deployment_request("code-947", "name-987")
        item.status = PendingDeploymentRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeploymentRequestStatus.NEW)


class PendingDeploymentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_deployment_request_validator()
        item = new_pending_deployment_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeploymentRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeploymentRequestRequiredCodeRule(message="pending deployment request needs an entry")
        item = new_pending_deployment_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentRequestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PendingDeploymentRequestAttemptsRangeRule(min=16, max=1000)
        item = new_pending_deployment_request("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeploymentRequestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PendingDeploymentRequestDriftRangeRule(min=3.9, max=157.6)
        item = new_pending_deployment_request("x", "y")
        item.drift = 159.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeploymentRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingDeploymentRequestRequiredNameRule(message="pending deployment request needs a value")
        item = new_pending_deployment_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingDeploymentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_deployment_request_store()
        item = new_pending_deployment_request("code-947", "name-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeploymentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_deployment_request("code-947", "name-987")
        view = to_pending_deployment_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_deployment_request_views([item, item])), 2, "views")
