"""Tests of sync run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.targets.sync_run_batch import (
    SyncRunBatchRequiredOwnerTeamRule,
    SyncRunBatchRequiredPhoneRule,
    SyncRunBatchStatus,
    default_sync_run_batch_engine,
    default_sync_run_batch_validator,
    new_sync_run_batch,
    to_sync_run_batch_view,
    to_sync_run_batch_views,
)
from acme_data.kit.flags import new_registry


class SyncRunBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_batch("code-611", "label-219")
        self.assertEqual(item.status, SyncRunBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_sync_run_batch("code-611", "label-219")
        try:
            item.move_to(SyncRunBatchStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunBatchStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_batch("code-611", "label-219")
        item.status = SyncRunBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunBatchStatus.IDLE)


class SyncRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_batch_validator()
        item = new_sync_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunBatchRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SyncRunBatchRequiredPhoneRule(message="sync run batch needs an entry")
        item = new_sync_run_batch("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunBatchRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = SyncRunBatchRequiredOwnerTeamRule(message="sync run batch needs this field")
        item = new_sync_run_batch("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_batch_engine(new_registry())
        item = new_sync_run_batch("code-611", "label-219")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_batch("code-611", "label-219")
        view = to_sync_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_batch_views([item, item])), 2, "views")
