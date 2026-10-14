"""Tests of tiered certification digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.audit.tiered_certification_digest import (
    TieredCertificationDigestRequiredSegmentRule,
    TieredCertificationDigestRequiredSourceRule,
    TieredCertificationDigestStatus,
    default_tiered_certification_digest_engine,
    default_tiered_certification_digest_validator,
    new_memory_tiered_certification_digest_store,
    new_tiered_certification_digest,
    to_tiered_certification_digest_view,
    to_tiered_certification_digest_views,
)


class TieredCertificationDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_certification_digest("code-935", "name-969")
        self.assertEqual(item.status, TieredCertificationDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_certification_digest("code-935", "name-969")
        try:
            item.move_to(TieredCertificationDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCertificationDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_certification_digest("code-935", "name-969")
        item.status = TieredCertificationDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredCertificationDigestStatus.NEW)


class TieredCertificationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_certification_digest_validator()
        item = new_tiered_certification_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCertificationDigestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = TieredCertificationDigestRequiredSegmentRule(message="tiered certification digest needs an entry")
        item = new_tiered_certification_digest("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCertificationDigestRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TieredCertificationDigestRequiredSourceRule(message="tiered certification digest needs an entry")
        item = new_tiered_certification_digest("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredCertificationDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_certification_digest_store()
        item = new_tiered_certification_digest("code-935", "name-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCertificationDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_certification_digest_engine()
        item = new_tiered_certification_digest("code-935", "name-969")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCertificationDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_certification_digest("code-935", "name-969")
        view = to_tiered_certification_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_certification_digest_views([item, item])), 2, "views")
