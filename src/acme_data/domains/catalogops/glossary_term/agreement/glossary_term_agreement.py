"""Glossary term agreements: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_review.primary_certification_review import (
    primary_certification_review_bucket,
)
from acme_data.domains.catalogops.certification.certification_review.scheduled_certification_profile import (
    ScheduledCertificationProfile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GlossaryTermAgreementStatus(StrEnum):
    """Where a glossary term agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermAgreement:
    """One glossary term agreement, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    tags: list[str]
    version: int
    attributes: dict[str, str]
    currency: str
    window_days: int
    drift: float
    minimum: float
    status: GlossaryTermAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermAgreementStatus) -> bool:
        match self.status:
            case GlossaryTermAgreementStatus.PROPOSED:
                return next_ == GlossaryTermAgreementStatus.REJECTED or next_ == GlossaryTermAgreementStatus.WITHDRAWN
            case GlossaryTermAgreementStatus.APPROVED:
                match next_:
                    case GlossaryTermAgreementStatus.REJECTED:
                        return True
                return False
            case GlossaryTermAgreementStatus.REJECTED:
                return next_ == GlossaryTermAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlossaryTermAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'glossary term agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.minimum - float(self.version), 2)

    def copy(self) -> GlossaryTermAgreement:
        return GlossaryTermAgreement(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            tags=self.tags,
            version=self.version,
            attributes=self.attributes,
            currency=self.currency,
            window_days=self.window_days,
            drift=self.drift,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_agreement(code: str, name: str) -> GlossaryTermAgreement:
    """Starts a glossary term agreement in status proposed."""
    return GlossaryTermAgreement(
        code=code,
        name=name,
        feature_name="",
        tags=[],
        version=0,
        attributes={},
        currency="",
        window_days=0,
        drift=0.0,
        minimum=0.0,
        status=GlossaryTermAgreementStatus.PROPOSED,
    )


class GlossaryTermAgreementRule(Protocol):
    """A rule a glossary term agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermAgreement) -> list[str]: ...


@dataclass
class GlossaryTermAgreementDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermAgreement) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermAgreementAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlossaryTermAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class GlossaryTermAgreementRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermAgreementRequiredFeatureNameRule:
    message: str

    def check(self, item: GlossaryTermAgreement) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermAgreementValidator:
    """Runs every rule of a glossary term agreement."""

    rules: list[GlossaryTermAgreementRule]

    def validate(self, item: GlossaryTermAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_agreement_validator() -> GlossaryTermAgreementValidator:
    return GlossaryTermAgreementValidator(
        rules=[GlossaryTermAgreementDriftRangeRule(min=10.0, max=4290.6), GlossaryTermAgreementAllowedNameRule(allowed=["lenient", "primary", "global"]), GlossaryTermAgreementRequiredCodeRule(message="glossary term agreement needs a value"), GlossaryTermAgreementRequiredFeatureNameRule(message="glossary term agreement needs a value")],
    )


class GlossaryTermAgreementStore(Protocol):
    """Keeps glossary term agreements by code."""

    def find(self, code: str) -> GlossaryTermAgreement | None: ...

    def save(self, item: GlossaryTermAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermAgreement]: ...


@dataclass
class MemoryGlossaryTermAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermAgreement]
    order: list[str]

    def find(self, code: str) -> GlossaryTermAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermAgreement) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[GlossaryTermAgreement]:
        out: list[GlossaryTermAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_agreement_store() -> GlossaryTermAgreementStore:
    return MemoryGlossaryTermAgreementStore(items={}, order=[])


@dataclass
class CachedGlossaryTermAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermAgreementStore
    entries: dict[str, GlossaryTermAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermAgreement]:
        return self.inner.list()


def new_cached_glossary_term_agreement_store(
    inner: MemoryGlossaryTermAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermAgreementStore:
    return CachedGlossaryTermAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermAgreementQuery:
    """Selects glossary term agreements. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermAgreement]) -> list[GlossaryTermAgreement]:
        matched: list[GlossaryTermAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_agreements(
    store: GlossaryTermAgreementStore,
    query: GlossaryTermAgreementQuery,
) -> list[GlossaryTermAgreement]:
    return query.apply(store.list())


@dataclass
class GlossaryTermAgreementView:
    """How screens and exports show a glossary term agreement."""

    code_text: str
    name: str
    feature_name_text: str
    version: str
    currency_text: str
    window_days_text: str
    drift_text: str
    minimum_text: str
    status_label: str


def to_glossary_term_agreement_view(item: GlossaryTermAgreement) -> GlossaryTermAgreementView:
    return GlossaryTermAgreementView(
        code_text=truncate(item.code, 40),
        name=item.name,
        feature_name_text=truncate(item.feature_name, 40),
        version=str(item.version),
        currency_text=item.currency,
        window_days_text=str(item.window_days),
        drift_text=format(item.drift, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_agreement_views(items: list[GlossaryTermAgreement]) -> list[GlossaryTermAgreementView]:
    views: list[GlossaryTermAgreementView] = []
    for item in items:
        views.append(to_glossary_term_agreement_view(item))
    return views


def sum_glossary_term_agreement_view(view: GlossaryTermAgreementView) -> float:
    parsed_version = int(view.version)
    parsed_window_days = int(view.window_days_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_version) + float(parsed_window_days) + parsed_drift


@dataclass
class GlossaryTermAgreementService:
    """Moves glossary term agreements through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermAgreementStore
    validator: GlossaryTermAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_agreement_service(
    store: GlossaryTermAgreementStore,
    clock: Clock,
) -> GlossaryTermAgreementService:
    return GlossaryTermAgreementService(
        store=store,
        validator=default_glossary_term_agreement_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_glossary_term_agreement_code(code: str) -> str:
    """Puts a glossary term agreement code in its canonical GTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTA-"):
        return clean
    return f"GTA-{clean.replace(' ', '-')}"


def glossary_term_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def glossary_term_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_certification_profiles_for_agreement(
    items: list[ScheduledCertificationProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_glossary_term_agreements_from_profile(
    items: list[ScheduledCertificationProfile],
) -> list[GlossaryTermAgreement]:
    out: list[GlossaryTermAgreement] = []
    for item in items:
        derived = new_glossary_term_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_glossary_term_agreement(item: GlossaryTermAgreement) -> str:
    return primary_certification_review_bucket(item.effective_volume())
