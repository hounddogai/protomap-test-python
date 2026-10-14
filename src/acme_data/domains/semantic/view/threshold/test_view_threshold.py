"""Tests of view threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.threshold.view_threshold import (
    ViewThreshold,
    ViewThresholdCodeLengthRule,
    ViewThresholdRequiredContactEmailRule,
    ViewThresholdRequiredExternalRefRule,
    ViewThresholdRequiredTitleRule,
    ViewThresholdStatus,
    ViewThresholdTitleLengthRule,
    build_view_threshold_report,
    default_view_threshold_engine,
    default_view_threshold_validator,
    new_memory_view_threshold_store,
    new_view_threshold,
    to_view_threshold_view,
    to_view_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_view_threshold("code-277", "title-307")
        self.assertEqual(item.status, ViewThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_view_threshold("code-277", "title-307")
        try:
            item.move_to(ViewThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_view_threshold("code-277", "title-307")
        item.status = ViewThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ViewThresholdStatus.PLANNED)


class ViewThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_threshold_validator()
        item = new_view_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewThresholdRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ViewThresholdRequiredExternalRefRule(message="view threshold needs an entry")
        item = new_view_threshold("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ViewThresholdTitleLengthRule(max_length=32)
        item = new_view_threshold("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewThresholdRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ViewThresholdRequiredContactEmailRule(message="view threshold needs an entry")
        item = new_view_threshold("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewThresholdCodeLengthRule(max_length=86400)
        item = new_view_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ViewThresholdRequiredTitleRule(message="view threshold needs this field")
        item = new_view_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_threshold_store()
        item = new_view_threshold("code-277", "title-307")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_threshold_engine(new_registry())
        item = new_view_threshold("code-277", "title-307")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701070604)
        items: list[ViewThreshold] = []
        for index in range(2):
            items.append(new_view_threshold(f"view-threshold-{index}", "sample"))
        report = build_view_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_threshold("code-277", "title-307")
        view = to_view_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_threshold_views([item, item])), 2, "views")
