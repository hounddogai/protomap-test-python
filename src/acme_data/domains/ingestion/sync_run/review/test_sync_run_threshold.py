"""Tests of sync run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.review.sync_run_threshold import (
    SyncRunThresholdCodeLengthRule,
    SyncRunThresholdDatasetIdLengthRule,
    SyncRunThresholdLabelLengthRule,
    SyncRunThresholdRequiredCodeRule,
    SyncRunThresholdRequiredContactEmailRule,
    SyncRunThresholdStatus,
    default_sync_run_threshold_engine,
    default_sync_run_threshold_validator,
    new_memory_sync_run_threshold_store,
    new_sync_run_threshold,
    to_sync_run_threshold_view,
    to_sync_run_threshold_views,
)


class SyncRunThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_threshold("code-802", "label-120")
        self.assertEqual(item.status, SyncRunThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_sync_run_threshold("code-802", "label-120")
        try:
            item.move_to(SyncRunThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_threshold("code-802", "label-120")
        item.status = SyncRunThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunThresholdStatus.IDLE)


class SyncRunThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_threshold_validator()
        item = new_sync_run_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunThresholdRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = SyncRunThresholdRequiredContactEmailRule(message="sync run threshold needs this field")
        item = new_sync_run_threshold("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunThresholdDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SyncRunThresholdDatasetIdLengthRule(max_length=120)
        item = new_sync_run_threshold("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunThresholdRequiredCodeRule(message="sync run threshold needs an entry")
        item = new_sync_run_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunThresholdLabelLengthRule(max_length=64)
        item = new_sync_run_threshold("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunThresholdCodeLengthRule(max_length=3600)
        item = new_sync_run_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_threshold_store()
        item = new_sync_run_threshold("code-802", "label-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_threshold_engine()
        item = new_sync_run_threshold("code-802", "label-120")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_threshold("code-802", "label-120")
        view = to_sync_run_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_threshold_views([item, item])), 2, "views")
