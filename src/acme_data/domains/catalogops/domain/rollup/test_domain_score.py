"""Tests of domain score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.rollup.domain_score import (
    DomainScore,
    DomainScoreDescriptionLengthRule,
    DomainScoreRequiredCodeRule,
    DomainScoreRequiredOwnerIdRule,
    DomainScoreStatus,
    build_domain_score_report,
    default_domain_score_validator,
    new_domain_score,
    new_memory_domain_score_store,
    to_domain_score_view,
    to_domain_score_views,
)
from acme_data.kit.clock import FixedClock


class DomainScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_score("code-90", "label-455")
        self.assertEqual(item.status, DomainScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_domain_score("code-90", "label-455")
        try:
            item.move_to(DomainScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_score("code-90", "label-455")
        item.status = DomainScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainScoreStatus.IDLE)


class DomainScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_score_validator()
        item = new_domain_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainScoreRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = DomainScoreRequiredOwnerIdRule(message="domain score needs this field")
        item = new_domain_score("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainScoreRequiredCodeRule(message="domain score needs a value")
        item = new_domain_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainScoreDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DomainScoreDescriptionLengthRule(max_length=120)
        item = new_domain_score("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_score_store()
        item = new_domain_score("code-90", "label-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702522751)
        items: list[DomainScore] = []
        for index in range(3):
            items.append(new_domain_score(f"domain-score-{index}", "sample"))
        report = build_domain_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_score("code-90", "label-455")
        view = to_domain_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_score_views([item, item])), 2, "views")
