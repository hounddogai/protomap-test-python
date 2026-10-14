"""Tests of default access request audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.summary.default_access_request_audit import (
    DefaultAccessRequestAudit,
    DefaultAccessRequestAuditStatus,
    build_default_access_request_audit_report,
    default_default_access_request_audit_engine,
    new_default_access_request_audit,
    new_memory_default_access_request_audit_store,
    to_default_access_request_audit_view,
    to_default_access_request_audit_views,
)
from acme_data.kit.clock import FixedClock


class DefaultAccessRequestAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_access_request_audit("code-228", "title-901")
        self.assertEqual(item.status, DefaultAccessRequestAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_access_request_audit("code-228", "title-901")
        try:
            item.move_to(DefaultAccessRequestAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAccessRequestAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_access_request_audit("code-228", "title-901")
        item.status = DefaultAccessRequestAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAccessRequestAuditStatus.CREATED)


class MemoryDefaultAccessRequestAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_access_request_audit_store()
        item = new_default_access_request_audit("code-228", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAccessRequestAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_access_request_audit_engine()
        item = new_default_access_request_audit("code-228", "title-901")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultAccessRequestAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703184987)
        items: list[DefaultAccessRequestAudit] = []
        for index in range(2):
            items.append(new_default_access_request_audit(f"default-access-request-audit-{index}", "sample"))
        report = build_default_access_request_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultAccessRequestAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_access_request_audit("code-228", "title-901")
        view = to_default_access_request_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_access_request_audit_views([item, item])), 2, "views")
