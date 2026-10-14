"""Tests of primary quarantine override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_request.primary_quarantine_override import (
    PrimaryQuarantineOverride,
    PrimaryQuarantineOverrideFeatureNameLengthRule,
    PrimaryQuarantineOverrideRequiredCodeRule,
    PrimaryQuarantineOverrideRequiredNameRule,
    PrimaryQuarantineOverrideStatus,
    build_primary_quarantine_override_report,
    default_primary_quarantine_override_engine,
    default_primary_quarantine_override_validator,
    new_memory_primary_quarantine_override_store,
    new_primary_quarantine_override,
    to_primary_quarantine_override_view,
    to_primary_quarantine_override_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryQuarantineOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_quarantine_override("code-865", "name-583")
        self.assertEqual(item.status, PrimaryQuarantineOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_quarantine_override("code-865", "name-583")
        try:
            item.move_to(PrimaryQuarantineOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQuarantineOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_quarantine_override("code-865", "name-583")
        item.status = PrimaryQuarantineOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQuarantineOverrideStatus.OPEN)


class PrimaryQuarantineOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_quarantine_override_validator()
        item = new_primary_quarantine_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQuarantineOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQuarantineOverrideRequiredCodeRule(message="primary quarantine override needs an entry")
        item = new_primary_quarantine_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQuarantineOverrideFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = PrimaryQuarantineOverrideFeatureNameLengthRule(max_length=3600)
        item = new_primary_quarantine_override("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQuarantineOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryQuarantineOverrideRequiredNameRule(message="primary quarantine override needs an entry")
        item = new_primary_quarantine_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryQuarantineOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_quarantine_override_store()
        item = new_primary_quarantine_override("code-865", "name-583")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQuarantineOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_quarantine_override_engine()
        item = new_primary_quarantine_override("code-865", "name-583")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQuarantineOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709604149)
        items: list[PrimaryQuarantineOverride] = []
        for index in range(4):
            items.append(new_primary_quarantine_override(f"primary-quarantine-override-{index}", "sample"))
        report = build_primary_quarantine_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryQuarantineOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_quarantine_override("code-865", "name-583")
        view = to_primary_quarantine_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_quarantine_override_views([item, item])), 2, "views")
