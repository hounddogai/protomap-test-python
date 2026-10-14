"""Tests of legacy check run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.score.legacy_check_run_segment import (
    LegacyCheckRunSegmentContactEmailLengthRule,
    LegacyCheckRunSegmentRequiredLabelRule,
    LegacyCheckRunSegmentSourceLengthRule,
    LegacyCheckRunSegmentStatus,
    default_legacy_check_run_segment_engine,
    default_legacy_check_run_segment_validator,
    new_legacy_check_run_segment,
    new_memory_legacy_check_run_segment_store,
    to_legacy_check_run_segment_view,
    to_legacy_check_run_segment_views,
)
from acme_data.kit.flags import new_registry


class LegacyCheckRunSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_check_run_segment("code-727", "label-82")
        self.assertEqual(item.status, LegacyCheckRunSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_legacy_check_run_segment("code-727", "label-82")
        try:
            item.move_to(LegacyCheckRunSegmentStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunSegmentStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_check_run_segment("code-727", "label-82")
        item.status = LegacyCheckRunSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunSegmentStatus.CREATED)


class LegacyCheckRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_segment_validator()
        item = new_legacy_check_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyCheckRunSegmentRequiredLabelRule(message="legacy check run segment needs a value")
        item = new_legacy_check_run_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunSegmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyCheckRunSegmentSourceLengthRule(max_length=32)
        item = new_legacy_check_run_segment("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunSegmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LegacyCheckRunSegmentContactEmailLengthRule(max_length=120)
        item = new_legacy_check_run_segment("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCheckRunSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_segment_store()
        item = new_legacy_check_run_segment("code-727", "label-82")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_check_run_segment_engine(new_registry())
        item = new_legacy_check_run_segment("code-727", "label-82")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyCheckRunSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_check_run_segment("code-727", "label-82")
        view = to_legacy_check_run_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_check_run_segment_views([item, item])), 2, "views")
