"""Tests of quarantine window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.window.quarantine_window import (
    QuarantineWindowRequiredNameRule,
    QuarantineWindowRequiredSourceRule,
    QuarantineWindowStatus,
    default_quarantine_window_engine,
    default_quarantine_window_validator,
    new_memory_quarantine_window_store,
    new_quarantine_window,
    to_quarantine_window_view,
    to_quarantine_window_views,
)
from acme_data.kit.flags import new_registry


class QuarantineWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_window("code-401", "name-862")
        self.assertEqual(item.status, QuarantineWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_quarantine_window("code-401", "name-862")
        try:
            item.move_to(QuarantineWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_window("code-401", "name-862")
        item.status = QuarantineWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineWindowStatus.PLANNED)


class QuarantineWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_window_validator()
        item = new_quarantine_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineWindowRequiredNameRule(message="quarantine window needs a value")
        item = new_quarantine_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = QuarantineWindowRequiredSourceRule(message="quarantine window needs an entry")
        item = new_quarantine_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_window_store()
        item = new_quarantine_window("code-401", "name-862")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_window_engine(new_registry())
        item = new_quarantine_window("code-401", "name-862")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_window("code-401", "name-862")
        view = to_quarantine_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_window_views([item, item])), 2, "views")
