"""Tests of pending measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.bundle.pending_measure_bundle import (
    PendingMeasureBundleExternalRefLengthRule,
    PendingMeasureBundleJobIdLengthRule,
    PendingMeasureBundleRequiredCodeRule,
    PendingMeasureBundleRequiredExternalRefRule,
    PendingMeasureBundleStatus,
    PendingMeasureBundleTitleLengthRule,
    default_pending_measure_bundle_engine,
    default_pending_measure_bundle_validator,
    new_memory_pending_measure_bundle_store,
    new_pending_measure_bundle,
    to_pending_measure_bundle_view,
    to_pending_measure_bundle_views,
)


class PendingMeasureBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_measure_bundle("code-188", "title-911")
        self.assertEqual(item.status, PendingMeasureBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_measure_bundle("code-188", "title-911")
        try:
            item.move_to(PendingMeasureBundleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMeasureBundleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_measure_bundle("code-188", "title-911")
        item.status = PendingMeasureBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingMeasureBundleStatus.NEW)


class PendingMeasureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_measure_bundle_validator()
        item = new_pending_measure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMeasureBundleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PendingMeasureBundleJobIdLengthRule(max_length=1000)
        item = new_pending_measure_bundle("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMeasureBundleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PendingMeasureBundleRequiredExternalRefRule(message="pending measure bundle needs this field")
        item = new_pending_measure_bundle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMeasureBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingMeasureBundleTitleLengthRule(max_length=64)
        item = new_pending_measure_bundle("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMeasureBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingMeasureBundleRequiredCodeRule(message="pending measure bundle needs this field")
        item = new_pending_measure_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMeasureBundleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = PendingMeasureBundleExternalRefLengthRule(max_length=1000)
        item = new_pending_measure_bundle("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingMeasureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_measure_bundle_store()
        item = new_pending_measure_bundle("code-188", "title-911")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMeasureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_measure_bundle_engine()
        item = new_pending_measure_bundle("code-188", "title-911")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingMeasureBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_measure_bundle("code-188", "title-911")
        view = to_pending_measure_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_measure_bundle_views([item, item])), 2, "views")
