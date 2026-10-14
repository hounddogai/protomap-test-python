"""Legacy replay agreements: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.manifests.topic_slot import TopicSlot, topic_slot_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LegacyReplayAgreementStatus(StrEnum):
    """Where a legacy replay agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyReplayAgreement:
    """A legacy replay agreement as the replay team keeps it."""

    code: str
    title: str
    limit: int
    quantity: int
    contact_email: str
    timezone: str
    batch_size: int
    status: LegacyReplayAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyReplayAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyReplayAgreementStatus) -> bool:
        match self.status:
            case LegacyReplayAgreementStatus.CREATED:
                match next_:
                    case LegacyReplayAgreementStatus.PUBLISHED:
                        return True
                return False
            case LegacyReplayAgreementStatus.VALIDATED:
                match next_:
                    case LegacyReplayAgreementStatus.PUBLISHED | LegacyReplayAgreementStatus.RETIRED:
                        return True
                return False
            case LegacyReplayAgreementStatus.PUBLISHED:
                return next_ == LegacyReplayAgreementStatus.RETIRED
        return False

    def move_to(self, next_: LegacyReplayAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy replay agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy replay agreement'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.limit) + float(self.quantity), 2)

    def copy(self) -> LegacyReplayAgreement:
        return LegacyReplayAgreement(
            code=self.code,
            title=self.title,
            limit=self.limit,
            quantity=self.quantity,
            contact_email=self.contact_email,
            timezone=self.timezone,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_replay_agreement(code: str, title: str) -> LegacyReplayAgreement:
    """Starts a legacy replay agreement in status created."""
    return LegacyReplayAgreement(
        code=code,
        title=title,
        limit=0,
        quantity=0,
        contact_email="",
        timezone="",
        batch_size=0,
        status=LegacyReplayAgreementStatus.CREATED,
    )


class LegacyReplayAgreementRule(Protocol):
    """A rule a legacy replay agreement must pass. Check returns its problems, or none."""

    def check(self, item: LegacyReplayAgreement) -> list[str]: ...


@dataclass
class LegacyReplayAgreementBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyReplayAgreement) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class LegacyReplayAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyReplayAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class LegacyReplayAgreementLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyReplayAgreement) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyReplayAgreementTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyReplayAgreement) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyReplayAgreementValidator:
    """Runs every rule of a legacy replay agreement."""

    rules: list[LegacyReplayAgreementRule]

    def validate(self, item: LegacyReplayAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyReplayAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyReplayAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_replay_agreement_validator() -> LegacyReplayAgreementValidator:
    return LegacyReplayAgreementValidator(
        rules=[LegacyReplayAgreementBatchSizeRangeRule(min=16, max=120), LegacyReplayAgreementAllowedCodeRule(allowed=["default"]), LegacyReplayAgreementLimitRangeRule(min=120, max=255), LegacyReplayAgreementTimezoneLengthRule(max_length=64)],
    )


class LegacyReplayAgreementStore(Protocol):
    """Keeps legacy replay agreements by code."""

    def find(self, code: str) -> LegacyReplayAgreement | None: ...

    def save(self, item: LegacyReplayAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyReplayAgreement]: ...


@dataclass
class MemoryLegacyReplayAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyReplayAgreement]
    order: list[str]

    def find(self, code: str) -> LegacyReplayAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyReplayAgreement) -> None:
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

    def list(self) -> list[LegacyReplayAgreement]:
        out: list[LegacyReplayAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_replay_agreement_store() -> LegacyReplayAgreementStore:
    return MemoryLegacyReplayAgreementStore(items={}, order=[])


@dataclass
class CachedLegacyReplayAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyReplayAgreementStore
    entries: dict[str, LegacyReplayAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyReplayAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyReplayAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyReplayAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyReplayAgreement]:
        return self.inner.list()


def new_cached_legacy_replay_agreement_store(
    inner: MemoryLegacyReplayAgreementStore,
    ttl: int,
    clock: Clock,
) -> LegacyReplayAgreementStore:
    return CachedLegacyReplayAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyReplayAgreementQuery:
    """Selects legacy replay agreements. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyReplayAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyReplayAgreement]) -> list[LegacyReplayAgreement]:
        matched: list[LegacyReplayAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_replay_agreements(
    store: LegacyReplayAgreementStore,
    query: LegacyReplayAgreementQuery,
) -> list[LegacyReplayAgreement]:
    return query.apply(store.list())


@dataclass
class LegacyReplayAgreementView:
    """How screens and exports show a legacy replay agreement."""

    code: str
    title: str
    limit: str
    quantity: str
    contact_email: str
    timezone_text: str
    batch_size: str
    status_label: str


def to_legacy_replay_agreement_view(item: LegacyReplayAgreement) -> LegacyReplayAgreementView:
    return LegacyReplayAgreementView(
        code=item.code,
        title=item.title,
        limit=str(item.limit),
        quantity=str(item.quantity),
        contact_email=item.contact_email,
        timezone_text=item.timezone,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_replay_agreement_views(items: list[LegacyReplayAgreement]) -> list[LegacyReplayAgreementView]:
    views: list[LegacyReplayAgreementView] = []
    for item in items:
        views.append(to_legacy_replay_agreement_view(item))
    return views


def sum_legacy_replay_agreement_view(view: LegacyReplayAgreementView) -> float:
    parsed_limit = int(view.limit)
    parsed_quantity = int(view.quantity)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_limit) + float(parsed_quantity) + float(parsed_batch_size)


def legacy_replay_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_legacy_replay_agreement_code(code: str) -> str:
    """Puts a legacy replay agreement code in its canonical LRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRA-"):
        return clean
    return f"LRA-{clean.replace(' ', '-')}"


def summarize_topic_slots_for_agreement(items: list[TopicSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_replay_agreements_from_slot(items: list[TopicSlot]) -> list[LegacyReplayAgreement]:
    out: list[LegacyReplayAgreement] = []
    for item in items:
        derived = new_legacy_replay_agreement(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_legacy_replay_agreement(item: LegacyReplayAgreement) -> str:
    return topic_slot_bucket(item.effective_load())
