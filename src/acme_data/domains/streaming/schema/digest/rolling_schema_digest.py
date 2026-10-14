"""Rolling schema digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingSchemaDigestStatus(StrEnum):
    """Where a rolling schema digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingSchemaDigest:
    """A rolling schema digest. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    unit: str
    column: str
    drift: float
    external_ref: str
    owner_team: str
    score: float
    status: RollingSchemaDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSchemaDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingSchemaDigestStatus) -> bool:
        match self.status:
            case RollingSchemaDigestStatus.CREATED:
                match next_:
                    case RollingSchemaDigestStatus.VALIDATED:
                        return True
                return False
            case RollingSchemaDigestStatus.VALIDATED:
                match next_:
                    case RollingSchemaDigestStatus.PUBLISHED | RollingSchemaDigestStatus.RETIRED:
                        return True
                return False
            case RollingSchemaDigestStatus.PUBLISHED:
                return next_ == RollingSchemaDigestStatus.RETIRED
        return False

    def move_to(self, next_: RollingSchemaDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schema digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling schema digest'} {self.code}"

    def net_load(self) -> float:
        return round(self.drift - self.score, 2)

    def copy(self) -> RollingSchemaDigest:
        return RollingSchemaDigest(
            code=self.code,
            title=self.title,
            visible=self.visible,
            unit=self.unit,
            column=self.column,
            drift=self.drift,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_schema_digest(code: str, title: str) -> RollingSchemaDigest:
    """Starts a rolling schema digest in status created."""
    return RollingSchemaDigest(
        code=code,
        title=title,
        visible=False,
        unit="",
        column="",
        drift=0.0,
        external_ref="",
        owner_team="",
        score=0.0,
        status=RollingSchemaDigestStatus.CREATED,
    )


class RollingSchemaDigestRule(Protocol):
    """A rule a rolling schema digest must pass. Check returns its problems, or none."""

    def check(self, item: RollingSchemaDigest) -> list[str]: ...


@dataclass
class RollingSchemaDigestVisibleGuardRule:
    limit: float

    def check(self, item: RollingSchemaDigest) -> list[str]:
        if item.visible and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingSchemaDigestDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingSchemaDigest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSchemaDigestScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollingSchemaDigest) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSchemaDigestCodeLengthRule:
    max_length: int

    def check(self, item: RollingSchemaDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSchemaDigestRequiredColumnRule:
    message: str

    def check(self, item: RollingSchemaDigest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSchemaDigestValidator:
    """Runs every rule of a rolling schema digest."""

    rules: list[RollingSchemaDigestRule]

    def validate(self, item: RollingSchemaDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingSchemaDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSchemaDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_schema_digest_validator() -> RollingSchemaDigestValidator:
    return RollingSchemaDigestValidator(
        rules=[RollingSchemaDigestVisibleGuardRule(limit=1.1), RollingSchemaDigestDriftRangeRule(min=4.3, max=4027.0), RollingSchemaDigestScoreRangeRule(min=4.2, max=556.9), RollingSchemaDigestCodeLengthRule(max_length=255), RollingSchemaDigestRequiredColumnRule(message="rolling schema digest needs this field")],
    )


class RollingSchemaDigestStore(Protocol):
    """Keeps rolling schema digests by code."""

    def find(self, code: str) -> RollingSchemaDigest | None: ...

    def save(self, item: RollingSchemaDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSchemaDigest]: ...


@dataclass
class MemoryRollingSchemaDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSchemaDigest]
    order: list[str]

    def find(self, code: str) -> RollingSchemaDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSchemaDigest) -> None:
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

    def list(self) -> list[RollingSchemaDigest]:
        out: list[RollingSchemaDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_schema_digest_store() -> RollingSchemaDigestStore:
    return MemoryRollingSchemaDigestStore(items={}, order=[])


@dataclass
class CachedRollingSchemaDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSchemaDigestStore
    entries: dict[str, RollingSchemaDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSchemaDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSchemaDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSchemaDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSchemaDigest]:
        return self.inner.list()


def new_cached_rolling_schema_digest_store(
    inner: MemoryRollingSchemaDigestStore,
    ttl: int,
    clock: Clock,
) -> RollingSchemaDigestStore:
    return CachedRollingSchemaDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSchemaDigestQuery:
    """Selects rolling schema digests. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSchemaDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSchemaDigest]) -> list[RollingSchemaDigest]:
        matched: list[RollingSchemaDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_schema_digests(
    store: RollingSchemaDigestStore,
    query: RollingSchemaDigestQuery,
) -> list[RollingSchemaDigest]:
    return query.apply(store.list())


@dataclass
class RollingSchemaDigestView:
    """How screens and exports show a rolling schema digest."""

    code: str
    title_text: str
    visible: str
    unit_text: str
    column: str
    drift: str
    external_ref: str
    owner_team_text: str
    score: str
    status_label: str


def to_rolling_schema_digest_view(item: RollingSchemaDigest) -> RollingSchemaDigestView:
    return RollingSchemaDigestView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 80),
        visible=f"{item.visible}",
        unit_text=item.unit,
        column=item.column,
        drift=format(item.drift, ".2f"),
        external_ref=item.external_ref,
        owner_team_text=item.owner_team,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_schema_digest_views(items: list[RollingSchemaDigest]) -> list[RollingSchemaDigestView]:
    views: list[RollingSchemaDigestView] = []
    for item in items:
        views.append(to_rolling_schema_digest_view(item))
    return views


def sum_rolling_schema_digest_view(view: RollingSchemaDigestView) -> float:
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    return parsed_drift + parsed_score


@dataclass
class RollingSchemaDigestService:
    """Moves rolling schema digests through their life cycle and keeps a journal of what it did."""

    store: RollingSchemaDigestStore
    validator: RollingSchemaDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schema digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSchemaDigestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schema digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSchemaDigestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rolling_schema_digest_service(store: RollingSchemaDigestStore, clock: Clock) -> RollingSchemaDigestService:
    return RollingSchemaDigestService(
        store=store,
        validator=default_rolling_schema_digest_validator(),
        clock=clock,
        journal=[],
    )


def rolling_schema_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_schema_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48942.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48942.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_schema_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
