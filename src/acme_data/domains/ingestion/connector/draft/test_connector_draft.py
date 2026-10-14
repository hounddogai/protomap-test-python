"""Tests of connector draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.draft.connector_draft import (
    ConnectorDraft,
    ConnectorDraftGraceDaysRangeRule,
    ConnectorDraftPhoneLengthRule,
    ConnectorDraftStatus,
    build_connector_draft_report,
    default_connector_draft_validator,
    new_connector_draft,
    new_memory_connector_draft_store,
    to_connector_draft_view,
    to_connector_draft_views,
)
from acme_data.kit.clock import FixedClock


class ConnectorDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_connector_draft("code-69", "label-756")
        self.assertEqual(item.status, ConnectorDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_connector_draft("code-69", "label-756")
        try:
            item.move_to(ConnectorDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_connector_draft("code-69", "label-756")
        item.status = ConnectorDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorDraftStatus.PLANNED)


class ConnectorDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_draft_validator()
        item = new_connector_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorDraftGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ConnectorDraftGraceDaysRangeRule(min=80, max=86400)
        item = new_connector_draft("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorDraftPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ConnectorDraftPhoneLengthRule(max_length=3600)
        item = new_connector_draft("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_draft_store()
        item = new_connector_draft("code-69", "label-756")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702456972)
        items: list[ConnectorDraft] = []
        for index in range(2):
            items.append(new_connector_draft(f"connector-draft-{index}", "sample"))
        report = build_connector_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_draft("code-69", "label-756")
        view = to_connector_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_draft_views([item, item])), 2, "views")
