"""Measure claims: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasureClaimStatus(StrEnum):
    """Where a measure claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MeasureClaim:
    """One measure claim, with what the planners need to act on it."""

    code: str
    name: str
    maximum: float
    channel: str
    owner_team: str
    active: bool
    score: float
    column: str
    status: MeasureClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureClaimStatus) -> bool:
        match self.status:
            case MeasureClaimStatus.REQUESTED:
                match next_:
                    case MeasureClaimStatus.EXPIRED:
                        return True
                return False
            case MeasureClaimStatus.GRANTED:
                match next_:
                    case MeasureClaimStatus.EXPIRED:
                        return True
                return False
            case MeasureClaimStatus.REVOKED:
                match next_:
                    case MeasureClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.score * self.maximum, 2)

    def copy(self) -> MeasureClaim:
        return MeasureClaim(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            channel=self.channel,
            owner_team=self.owner_team,
            active=self.active,
            score=self.score,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_measure_claim(code: str, name: str) -> MeasureClaim:
    """Starts a measure claim in status requested."""
    return MeasureClaim(
        code=code,
        name=name,
        maximum=0.0,
        channel="",
        owner_team="",
        active=False,
        score=0.0,
        column="",
        status=MeasureClaimStatus.REQUESTED,
    )


class MeasureClaimRule(Protocol):
    """A rule a measure claim must pass. Check returns its problems, or none."""

    def check(self, item: MeasureClaim) -> list[str]: ...


@dataclass
class MeasureClaimRequiredCodeRule:
    message: str

    def check(self, item: MeasureClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureClaimChannelLengthRule:
    max_length: int

    def check(self, item: MeasureClaim) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureClaimCodePrefixRule:
    prefix: str

    def check(self, item: MeasureClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureClaimRequiredNameRule:
    message: str

    def check(self, item: MeasureClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureClaimValidator:
    """Runs every rule of a measure claim."""

    rules: list[MeasureClaimRule]

    def validate(self, item: MeasureClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_claim_validator() -> MeasureClaimValidator:
    return MeasureClaimValidator(
        rules=[MeasureClaimRequiredCodeRule(message="measure claim needs a value"), MeasureClaimChannelLengthRule(max_length=32), MeasureClaimCodePrefixRule(prefix="REF"), MeasureClaimRequiredNameRule(message="measure claim needs this field")],
    )


class MeasureClaimStore(Protocol):
    """Keeps measure claims by code."""

    def find(self, code: str) -> MeasureClaim | None: ...

    def save(self, item: MeasureClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureClaim]: ...


@dataclass
class MemoryMeasureClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureClaim]
    order: list[str]

    def find(self, code: str) -> MeasureClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureClaim) -> None:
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

    def list(self) -> list[MeasureClaim]:
        out: list[MeasureClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_claim_store() -> MeasureClaimStore:
    return MemoryMeasureClaimStore(items={}, order=[])


@dataclass
class CachedMeasureClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureClaimStore
    entries: dict[str, MeasureClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureClaim]:
        return self.inner.list()


def new_cached_measure_claim_store(inner: MemoryMeasureClaimStore, ttl: int, clock: Clock) -> MeasureClaimStore:
    return CachedMeasureClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureClaimQuery:
    """Selects measure claims. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureClaim]) -> list[MeasureClaim]:
        matched: list[MeasureClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_claims(store: MeasureClaimStore, query: MeasureClaimQuery) -> list[MeasureClaim]:
    return query.apply(store.list())


@dataclass
class MeasureClaimView:
    """How screens and exports show a measure claim."""

    code: str
    name: str
    maximum: str
    channel_text: str
    owner_team: str
    active: str
    score: str
    column: str
    status_label: str


def to_measure_claim_view(item: MeasureClaim) -> MeasureClaimView:
    return MeasureClaimView(
        code=truncate(item.code, 80),
        name=item.name,
        maximum=format(item.maximum, ".2f"),
        channel_text=truncate(item.channel, 120),
        owner_team=truncate(item.owner_team, 64),
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_measure_claim_views(items: list[MeasureClaim]) -> list[MeasureClaimView]:
    views: list[MeasureClaimView] = []
    for item in items:
        views.append(to_measure_claim_view(item))
    return views


def sum_measure_claim_view(view: MeasureClaimView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_score = float(view.score)
    return parsed_maximum + parsed_score


@dataclass
class MeasureClaimService:
    """Moves measure claims through their life cycle and keeps a journal of what it did."""

    store: MeasureClaimStore
    validator: MeasureClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureClaimStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_measure_claim_service(store: MeasureClaimStore, clock: Clock) -> MeasureClaimService:
    return MeasureClaimService(store=store, validator=default_measure_claim_validator(), clock=clock, journal=[])


def probe_measure_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_measure_claim_code(code: str) -> str:
    """Puts a measure claim code in its canonical MC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MC-"):
        return clean
    return f"MC-{clean.replace(' ', '-')}"
