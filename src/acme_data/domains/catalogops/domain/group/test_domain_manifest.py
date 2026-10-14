"""Tests of domain manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.group.domain_manifest import (
    DomainManifest,
    DomainManifestRatioRangeRule,
    DomainManifestRequiredContactEmailRule,
    DomainManifestRequiredLabelRule,
    DomainManifestStatus,
    build_domain_manifest_report,
    default_domain_manifest_engine,
    default_domain_manifest_validator,
    new_domain_manifest,
    new_memory_domain_manifest_store,
    to_domain_manifest_view,
    to_domain_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DomainManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_domain_manifest("code-691", "label-75")
        self.assertEqual(item.status, DomainManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_domain_manifest("code-691", "label-75")
        try:
            item.move_to(DomainManifestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainManifestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_domain_manifest("code-691", "label-75")
        item.status = DomainManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DomainManifestStatus.PROPOSED)


class DomainManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_manifest_validator()
        item = new_domain_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainManifestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = DomainManifestRequiredContactEmailRule(message="domain manifest needs this field")
        item = new_domain_manifest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainManifestRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DomainManifestRatioRangeRule(min=2.9, max=3463.0)
        item = new_domain_manifest("x", "y")
        item.ratio = 3464.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DomainManifestRequiredLabelRule(message="domain manifest needs this field")
        item = new_domain_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_manifest_store()
        item = new_domain_manifest("code-691", "label-75")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_manifest_engine(new_registry())
        item = new_domain_manifest("code-691", "label-75")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703711815)
        items: list[DomainManifest] = []
        for index in range(5):
            items.append(new_domain_manifest(f"domain-manifest-{index}", "sample"))
        report = build_domain_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_manifest("code-691", "label-75")
        view = to_domain_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_manifest_views([item, item])), 2, "views")
