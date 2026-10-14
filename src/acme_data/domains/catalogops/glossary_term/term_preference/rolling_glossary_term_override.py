"""Rolling glossary term overrides: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.audit.certification_audit import CertificationAudit
from acme_data.domains.catalogops.certification.audit.tiered_certification_digest import (
    classify_tiered_certification_digest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingGlossaryTermOverrideStatus(StrEnum):
    """Where a rolling glossary term override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingGlossaryTermOverride:
    """A rolling glossary term override. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    reviewer: str
    job_id: str
    summary: str
    maximum: float
    status: RollingGlossaryTermOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGlossaryTermOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingGlossaryTermOverrideStatus) -> bool:
        match self.status:
            case RollingGlossaryTermOverrideStatus.PROPOSED:
                match next_:
                    case RollingGlossaryTermOverrideStatus.APPROVED | RollingGlossaryTermOverrideStatus.WITHDRAWN:
                        return True
                return False
            case RollingGlossaryTermOverrideStatus.APPROVED:
                return next_ == RollingGlossaryTermOverrideStatus.REJECTED or next_ == RollingGlossaryTermOverrideStatus.WITHDRAWN
            case RollingGlossaryTermOverrideStatus.REJECTED:
                return next_ == RollingGlossaryTermOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingGlossaryTermOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling glossary term override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling glossary term override'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.capacity) + self.maximum, 2)

    def copy(self) -> RollingGlossaryTermOverride:
        return RollingGlossaryTermOverride(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            reviewer=self.reviewer,
            job_id=self.job_id,
            summary=self.summary,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_glossary_term_override(code: str, title: str) -> RollingGlossaryTermOverride:
    """Starts a rolling glossary term override in status proposed."""
    return RollingGlossaryTermOverride(
        code=code,
        title=title,
        capacity=0,
        reviewer="",
        job_id="",
        summary="",
        maximum=0.0,
        status=RollingGlossaryTermOverrideStatus.PROPOSED,
    )


class RollingGlossaryTermOverrideRule(Protocol):
    """A rule a rolling glossary term override must pass. Check returns its problems, or none."""

    def check(self, item: RollingGlossaryTermOverride) -> list[str]: ...


@dataclass
class RollingGlossaryTermOverrideTitleLengthRule:
    max_length: int

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGlossaryTermOverrideCodeLengthRule:
    max_length: int

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGlossaryTermOverrideRequiredTitleRule:
    message: str

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGlossaryTermOverrideRequiredJobIdRule:
    message: str

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGlossaryTermOverrideMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RollingGlossaryTermOverrideJobIdLengthRule:
    max_length: int

    def check(self, item: RollingGlossaryTermOverride) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGlossaryTermOverrideValidator:
    """Runs every rule of a rolling glossary term override."""

    rules: list[RollingGlossaryTermOverrideRule]

    def validate(self, item: RollingGlossaryTermOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingGlossaryTermOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGlossaryTermOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_glossary_term_override_validator() -> RollingGlossaryTermOverrideValidator:
    return RollingGlossaryTermOverrideValidator(
        rules=[RollingGlossaryTermOverrideTitleLengthRule(max_length=64), RollingGlossaryTermOverrideCodeLengthRule(max_length=16), RollingGlossaryTermOverrideRequiredTitleRule(message="rolling glossary term override needs an entry"), RollingGlossaryTermOverrideRequiredJobIdRule(message="rolling glossary term override needs a value"), RollingGlossaryTermOverrideMaximumRangeRule(min=0.5, max=913.5), RollingGlossaryTermOverrideJobIdLengthRule(max_length=86400)],
    )


class RollingGlossaryTermOverrideStore(Protocol):
    """Keeps rolling glossary term overrides by code."""

    def find(self, code: str) -> RollingGlossaryTermOverride | None: ...

    def save(self, item: RollingGlossaryTermOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGlossaryTermOverride]: ...


@dataclass
class MemoryRollingGlossaryTermOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGlossaryTermOverride]
    order: list[str]

    def find(self, code: str) -> RollingGlossaryTermOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGlossaryTermOverride) -> None:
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

    def list(self) -> list[RollingGlossaryTermOverride]:
        out: list[RollingGlossaryTermOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_glossary_term_override_store() -> RollingGlossaryTermOverrideStore:
    return MemoryRollingGlossaryTermOverrideStore(items={}, order=[])


@dataclass
class CachedRollingGlossaryTermOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGlossaryTermOverrideStore
    entries: dict[str, RollingGlossaryTermOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGlossaryTermOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGlossaryTermOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGlossaryTermOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGlossaryTermOverride]:
        return self.inner.list()


def new_cached_rolling_glossary_term_override_store(
    inner: MemoryRollingGlossaryTermOverrideStore,
    ttl: int,
    clock: Clock,
) -> RollingGlossaryTermOverrideStore:
    return CachedRollingGlossaryTermOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGlossaryTermOverrideQuery:
    """Selects rolling glossary term overrides. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGlossaryTermOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGlossaryTermOverride]) -> list[RollingGlossaryTermOverride]:
        matched: list[RollingGlossaryTermOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_glossary_term_overrides(
    store: RollingGlossaryTermOverrideStore,
    query: RollingGlossaryTermOverrideQuery,
) -> list[RollingGlossaryTermOverride]:
    return query.apply(store.list())


@dataclass
class RollingGlossaryTermOverrideCoordinator:
    """Moves rolling glossary term overrides through their life cycle and keeps a journal of what it did."""

    store: RollingGlossaryTermOverrideStore
    validator: RollingGlossaryTermOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling glossary term override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGlossaryTermOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling glossary term override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGlossaryTermOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_rolling_glossary_term_override_coordinator(
    store: RollingGlossaryTermOverrideStore,
    clock: Clock,
) -> RollingGlossaryTermOverrideCoordinator:
    return RollingGlossaryTermOverrideCoordinator(
        store=store,
        validator=default_rolling_glossary_term_override_validator(),
        clock=clock,
        journal=[],
    )


def rolling_glossary_term_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_rolling_glossary_term_override_code(code: str) -> str:
    """Puts a rolling glossary term override code in its canonical RGTO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGTO-"):
        return clean
    return f"RGTO-{clean.replace(' ', '-')}"


def classify_rolling_glossary_term_override(score: float) -> str:
    """Names the band a rolling glossary term override score falls in."""
    if score < 46.9:
        return "critical"
    if score < 72.4:
        return "ok"
    return "high"


def probe_rolling_glossary_term_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-glossary-term-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_certification_audits_for_override(items: list[CertificationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rolling_glossary_term_overrides_from_audit(
    items: list[CertificationAudit],
) -> list[RollingGlossaryTermOverride]:
    out: list[RollingGlossaryTermOverride] = []
    for item in items:
        derived = new_rolling_glossary_term_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_rolling_glossary_term_override(item: RollingGlossaryTermOverride) -> str:
    return classify_tiered_certification_digest(item.projected_total())
