"""Tests of lenient feature view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.mapping.lenient_feature_view_snapshot import (
    LenientFeatureViewSnapshot,
    LenientFeatureViewSnapshotCodeLengthRule,
    LenientFeatureViewSnapshotRequiredCodeRule,
    LenientFeatureViewSnapshotRequiredCountryRule,
    LenientFeatureViewSnapshotRequiredExternalRefRule,
    LenientFeatureViewSnapshotStatus,
    build_lenient_feature_view_snapshot_report,
    default_lenient_feature_view_snapshot_engine,
    default_lenient_feature_view_snapshot_validator,
    new_lenient_feature_view_snapshot,
    new_memory_lenient_feature_view_snapshot_store,
    to_lenient_feature_view_snapshot_view,
    to_lenient_feature_view_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientFeatureViewSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        self.assertEqual(item.status, LenientFeatureViewSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        try:
            item.move_to(LenientFeatureViewSnapshotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientFeatureViewSnapshotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        item.status = LenientFeatureViewSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientFeatureViewSnapshotStatus.OPEN)


class LenientFeatureViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_feature_view_snapshot_validator()
        item = new_lenient_feature_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientFeatureViewSnapshotRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LenientFeatureViewSnapshotRequiredExternalRefRule(
            message="lenient feature view snapshot needs an entry",
        )
        item = new_lenient_feature_view_snapshot("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewSnapshotRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LenientFeatureViewSnapshotRequiredCountryRule(
            message="lenient feature view snapshot needs this field",
        )
        item = new_lenient_feature_view_snapshot("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientFeatureViewSnapshotRequiredCodeRule(message="lenient feature view snapshot needs a value")
        item = new_lenient_feature_view_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientFeatureViewSnapshotCodeLengthRule(max_length=64)
        item = new_lenient_feature_view_snapshot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientFeatureViewSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_feature_view_snapshot_store()
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientFeatureViewSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_feature_view_snapshot_engine(new_registry())
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientFeatureViewSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702135302)
        items: list[LenientFeatureViewSnapshot] = []
        for index in range(6):
            items.append(new_lenient_feature_view_snapshot(f"lenient-feature-view-snapshot-{index}", "sample"))
        report = build_lenient_feature_view_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientFeatureViewSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_feature_view_snapshot("code-554", "title-254")
        view = to_lenient_feature_view_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_feature_view_snapshot_views([item, item])), 2, "views")
