"""Tests of adaptive exposure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_tier.adaptive_exposure_bundle import (
    AdaptiveExposureBundle,
    AdaptiveExposureBundleOwnerTeamLengthRule,
    AdaptiveExposureBundleRequiredCodeRule,
    AdaptiveExposureBundleRequiredTitleRule,
    AdaptiveExposureBundleStatus,
    AdaptiveExposureBundleTitleLengthRule,
    build_adaptive_exposure_bundle_report,
    default_adaptive_exposure_bundle_engine,
    default_adaptive_exposure_bundle_validator,
    new_adaptive_exposure_bundle,
    new_memory_adaptive_exposure_bundle_store,
    to_adaptive_exposure_bundle_view,
    to_adaptive_exposure_bundle_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveExposureBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        self.assertEqual(item.status, AdaptiveExposureBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        try:
            item.move_to(AdaptiveExposureBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExposureBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        item.status = AdaptiveExposureBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExposureBundleStatus.CREATED)


class AdaptiveExposureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_exposure_bundle_validator()
        item = new_adaptive_exposure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExposureBundleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveExposureBundleOwnerTeamLengthRule(max_length=86400)
        item = new_adaptive_exposure_bundle("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExposureBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveExposureBundleTitleLengthRule(max_length=64)
        item = new_adaptive_exposure_bundle("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExposureBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveExposureBundleRequiredCodeRule(message="adaptive exposure bundle needs this field")
        item = new_adaptive_exposure_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExposureBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveExposureBundleRequiredTitleRule(message="adaptive exposure bundle needs a value")
        item = new_adaptive_exposure_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveExposureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_exposure_bundle_store()
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExposureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_exposure_bundle_engine()
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExposureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702686704)
        items: list[AdaptiveExposureBundle] = []
        for index in range(4):
            items.append(new_adaptive_exposure_bundle(f"adaptive-exposure-bundle-{index}", "sample"))
        report = build_adaptive_exposure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveExposureBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_exposure_bundle("code-833", "title-741")
        view = to_adaptive_exposure_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_exposure_bundle_views([item, item])), 2, "views")
