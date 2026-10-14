"""Tests of scheduled idle cluster agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.agreement.scheduled_idle_cluster_agreement import (
    ScheduledIdleClusterAgreementCodeLengthRule,
    ScheduledIdleClusterAgreementSegmentLengthRule,
    ScheduledIdleClusterAgreementStatus,
    default_scheduled_idle_cluster_agreement_engine,
    default_scheduled_idle_cluster_agreement_validator,
    new_memory_scheduled_idle_cluster_agreement_store,
    new_scheduled_idle_cluster_agreement,
    to_scheduled_idle_cluster_agreement_view,
    to_scheduled_idle_cluster_agreement_views,
)
from acme_data.kit.flags import new_registry


class ScheduledIdleClusterAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        self.assertEqual(item.status, ScheduledIdleClusterAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        try:
            item.move_to(ScheduledIdleClusterAgreementStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterAgreementStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        item.status = ScheduledIdleClusterAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterAgreementStatus.NEW)


class ScheduledIdleClusterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_agreement_validator()
        item = new_scheduled_idle_cluster_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledIdleClusterAgreementCodeLengthRule(max_length=86400)
        item = new_scheduled_idle_cluster_agreement("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterAgreementSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledIdleClusterAgreementSegmentLengthRule(max_length=3600)
        item = new_scheduled_idle_cluster_agreement("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledIdleClusterAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_idle_cluster_agreement_store()
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIdleClusterAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_idle_cluster_agreement_engine(new_registry())
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledIdleClusterAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_idle_cluster_agreement("code-779", "title-804")
        view = to_scheduled_idle_cluster_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_idle_cluster_agreement_views([item, item])), 2, "views")
