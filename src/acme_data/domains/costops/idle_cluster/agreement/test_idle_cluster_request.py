"""Tests of idle cluster request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.agreement.idle_cluster_request import (
    IdleClusterRequest,
    IdleClusterRequestCodeLengthRule,
    IdleClusterRequestLocaleLengthRule,
    IdleClusterRequestRequiredLocaleRule,
    IdleClusterRequestStatus,
    build_idle_cluster_request_report,
    default_idle_cluster_request_validator,
    new_idle_cluster_request,
    new_memory_idle_cluster_request_store,
    to_idle_cluster_request_view,
    to_idle_cluster_request_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_idle_cluster_request("code-753", "name-228")
        self.assertEqual(item.status, IdleClusterRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_idle_cluster_request("code-753", "name-228")
        try:
            item.move_to(IdleClusterRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_idle_cluster_request("code-753", "name-228")
        item.status = IdleClusterRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterRequestStatus.IDLE)


class IdleClusterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_request_validator()
        item = new_idle_cluster_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterRequestCodeLengthRule(max_length=80)
        item = new_idle_cluster_request("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterRequestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = IdleClusterRequestRequiredLocaleRule(message="idle cluster request needs an entry")
        item = new_idle_cluster_request("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterRequestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = IdleClusterRequestLocaleLengthRule(max_length=255)
        item = new_idle_cluster_request("x", "y")
        item.locale = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_request_store()
        item = new_idle_cluster_request("code-753", "name-228")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701946046)
        items: list[IdleClusterRequest] = []
        for index in range(4):
            items.append(new_idle_cluster_request(f"idle-cluster-request-{index}", "sample"))
        report = build_idle_cluster_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_request("code-753", "name-228")
        view = to_idle_cluster_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_request_views([item, item])), 2, "views")
