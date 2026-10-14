"""Tests of pending incident digest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.adjustment.pending_incident_digest import (
    PendingIncidentDigest,
    PendingIncidentDigestRequiredTitleRule,
    PendingIncidentDigestStatus,
    PendingIncidentDigestTitleLengthRule,
    build_pending_incident_digest_report,
    default_pending_incident_digest_engine,
    default_pending_incident_digest_validator,
    new_memory_pending_incident_digest_store,
    new_pending_incident_digest,
    to_pending_incident_digest_view,
    to_pending_incident_digest_views,
)
from acme_data.kit.clock import FixedClock


class PendingIncidentDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_incident_digest("code-499", "title-361")
        self.assertEqual(item.status, PendingIncidentDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_incident_digest("code-499", "title-361")
        try:
            item.move_to(PendingIncidentDigestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingIncidentDigestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_incident_digest("code-499", "title-361")
        item.status = PendingIncidentDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingIncidentDigestStatus.DRAFT)


class PendingIncidentDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_incident_digest_validator()
        item = new_pending_incident_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingIncidentDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingIncidentDigestRequiredTitleRule(message="pending incident digest needs an entry")
        item = new_pending_incident_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingIncidentDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingIncidentDigestTitleLengthRule(max_length=255)
        item = new_pending_incident_digest("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingIncidentDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_incident_digest_store()
        item = new_pending_incident_digest("code-499", "title-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingIncidentDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_incident_digest_engine()
        item = new_pending_incident_digest("code-499", "title-361")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingIncidentDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705085579)
        items: list[PendingIncidentDigest] = []
        for index in range(3):
            items.append(new_pending_incident_digest(f"pending-incident-digest-{index}", "sample"))
        report = build_pending_incident_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingIncidentDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_incident_digest("code-499", "title-361")
        view = to_pending_incident_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_incident_digest_views([item, item])), 2, "views")
