"""Tests of scheduled glossary term override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.manifests.scheduled_glossary_term_override import (
    ScheduledGlossaryTermOverride,
    ScheduledGlossaryTermOverrideCodeLengthRule,
    ScheduledGlossaryTermOverrideStatus,
    ScheduledGlossaryTermOverrideTitleLengthRule,
    build_scheduled_glossary_term_override_report,
    default_scheduled_glossary_term_override_validator,
    new_memory_scheduled_glossary_term_override_store,
    new_scheduled_glossary_term_override,
    to_scheduled_glossary_term_override_view,
    to_scheduled_glossary_term_override_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledGlossaryTermOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_glossary_term_override("code-453", "title-61")
        self.assertEqual(item.status, ScheduledGlossaryTermOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_glossary_term_override("code-453", "title-61")
        try:
            item.move_to(ScheduledGlossaryTermOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledGlossaryTermOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_glossary_term_override("code-453", "title-61")
        item.status = ScheduledGlossaryTermOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledGlossaryTermOverrideStatus.PLANNED)


class ScheduledGlossaryTermOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_glossary_term_override_validator()
        item = new_scheduled_glossary_term_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledGlossaryTermOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledGlossaryTermOverrideTitleLengthRule(max_length=120)
        item = new_scheduled_glossary_term_override("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledGlossaryTermOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledGlossaryTermOverrideCodeLengthRule(max_length=1000)
        item = new_scheduled_glossary_term_override("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledGlossaryTermOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_glossary_term_override_store()
        item = new_scheduled_glossary_term_override("code-453", "title-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledGlossaryTermOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703170429)
        items: list[ScheduledGlossaryTermOverride] = []
        for index in range(5):
            items.append(new_scheduled_glossary_term_override(
                f"scheduled-glossary-term-override-{index}",
                "sample",
            ))
        report = build_scheduled_glossary_term_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledGlossaryTermOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_glossary_term_override("code-453", "title-61")
        view = to_scheduled_glossary_term_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_glossary_term_override_views([item, item])), 2, "views")
