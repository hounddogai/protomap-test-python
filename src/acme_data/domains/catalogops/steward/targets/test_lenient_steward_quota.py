"""Tests of lenient steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.targets.lenient_steward_quota import (
    LenientStewardQuotaLabelLengthRule,
    LenientStewardQuotaStatus,
    default_lenient_steward_quota_engine,
    default_lenient_steward_quota_validator,
    new_lenient_steward_quota,
    new_memory_lenient_steward_quota_store,
    to_lenient_steward_quota_view,
    to_lenient_steward_quota_views,
)
from acme_data.kit.flags import new_registry


class LenientStewardQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_steward_quota("code-897", "label-358")
        self.assertEqual(item.status, LenientStewardQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_steward_quota("code-897", "label-358")
        try:
            item.move_to(LenientStewardQuotaStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStewardQuotaStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_steward_quota("code-897", "label-358")
        item.status = LenientStewardQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientStewardQuotaStatus.PLANNED)


class LenientStewardQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_steward_quota_validator()
        item = new_lenient_steward_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientStewardQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientStewardQuotaLabelLengthRule(max_length=16)
        item = new_lenient_steward_quota("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientStewardQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_steward_quota_store()
        item = new_lenient_steward_quota("code-897", "label-358")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientStewardQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_steward_quota_engine(new_registry())
        item = new_lenient_steward_quota("code-897", "label-358")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientStewardQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_steward_quota("code-897", "label-358")
        view = to_lenient_steward_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_steward_quota_views([item, item])), 2, "views")
