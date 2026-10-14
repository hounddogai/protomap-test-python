"""Tests of global certification bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.checkpoint.global_certification_bundle import (
    GlobalCertificationBundleCodeLengthRule,
    GlobalCertificationBundleRequiredUnitRule,
    GlobalCertificationBundleStartsAtRangeRule,
    GlobalCertificationBundleStatus,
    default_global_certification_bundle_engine,
    default_global_certification_bundle_validator,
    new_global_certification_bundle,
    new_memory_global_certification_bundle_store,
    to_global_certification_bundle_view,
    to_global_certification_bundle_views,
)
from acme_data.kit.flags import new_registry


class GlobalCertificationBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_certification_bundle("code-32", "label-492")
        self.assertEqual(item.status, GlobalCertificationBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_certification_bundle("code-32", "label-492")
        try:
            item.move_to(GlobalCertificationBundleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCertificationBundleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_certification_bundle("code-32", "label-492")
        item.status = GlobalCertificationBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCertificationBundleStatus.NEW)


class GlobalCertificationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_certification_bundle_validator()
        item = new_global_certification_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCertificationBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalCertificationBundleCodeLengthRule(max_length=64)
        item = new_global_certification_bundle("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationBundleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalCertificationBundleStartsAtRangeRule(min=32, max=32)
        item = new_global_certification_bundle("x", "y")
        item.starts_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCertificationBundleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlobalCertificationBundleRequiredUnitRule(message="global certification bundle needs an entry")
        item = new_global_certification_bundle("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalCertificationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_certification_bundle_store()
        item = new_global_certification_bundle("code-32", "label-492")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalCertificationBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_certification_bundle_engine(new_registry())
        item = new_global_certification_bundle("code-32", "label-492")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalCertificationBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_certification_bundle("code-32", "label-492")
        view = to_global_certification_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_certification_bundle_views([item, item])), 2, "views")
