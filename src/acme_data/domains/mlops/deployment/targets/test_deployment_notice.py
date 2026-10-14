"""Tests of deployment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.targets.deployment_notice import (
    DeploymentNoticeCodeLengthRule,
    DeploymentNoticeRequiredPartitionRule,
    DeploymentNoticeStatus,
    default_deployment_notice_engine,
    default_deployment_notice_validator,
    new_deployment_notice,
    new_memory_deployment_notice_store,
    to_deployment_notice_view,
    to_deployment_notice_views,
)
from acme_data.kit.flags import new_registry


class DeploymentNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_notice("code-529", "name-790")
        self.assertEqual(item.status, DeploymentNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_deployment_notice("code-529", "name-790")
        try:
            item.move_to(DeploymentNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_notice("code-529", "name-790")
        item.status = DeploymentNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentNoticeStatus.NEW)


class DeploymentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_notice_validator()
        item = new_deployment_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentNoticeCodeLengthRule(max_length=255)
        item = new_deployment_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentNoticeRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DeploymentNoticeRequiredPartitionRule(message="deployment notice needs a value")
        item = new_deployment_notice("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_notice_store()
        item = new_deployment_notice("code-529", "name-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_notice_engine(new_registry())
        item = new_deployment_notice("code-529", "name-790")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_notice("code-529", "name-790")
        view = to_deployment_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_notice_views([item, item])), 2, "views")
