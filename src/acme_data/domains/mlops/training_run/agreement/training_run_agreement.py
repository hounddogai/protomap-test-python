"""Training run agreements: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunAgreementStatus(StrEnum):
    """Where a training run agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TrainingRunAgreement:
    """A training run agreement as the training run team keeps it."""

    code: str
    name: str
    schema_version: int
    owner_id: str
    checksum: str
    version: int
    status: TrainingRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunAgreementStatus) -> bool:
        match self.status:
            case TrainingRunAgreementStatus.DRAFT:
                return next_ == TrainingRunAgreementStatus.PENDING or next_ == TrainingRunAgreementStatus.ACTIVE
            case TrainingRunAgreementStatus.PENDING:
                match next_:
                    case TrainingRunAgreementStatus.SUSPENDED:
                        return True
                return False
            case TrainingRunAgreementStatus.ACTIVE:
                match next_:
                    case TrainingRunAgreementStatus.SUSPENDED | TrainingRunAgreementStatus.CLOSED:
                        return True
                return False
            case TrainingRunAgreementStatus.SUSPENDED:
                return next_ == TrainingRunAgreementStatus.CLOSED
        return False

    def move_to(self, next_: TrainingRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) + float(self.version), 2)

    def copy(self) -> TrainingRunAgreement:
        return TrainingRunAgreement(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            checksum=self.checksum,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_agreement(code: str, name: str) -> TrainingRunAgreement:
    """Starts a training run agreement in status draft."""
    return TrainingRunAgreement(
        code=code,
        name=name,
        schema_version=0,
        owner_id="",
        checksum="",
        version=0,
        status=TrainingRunAgreementStatus.DRAFT,
    )


class TrainingRunAgreementRule(Protocol):
    """A rule a training run agreement must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunAgreement) -> list[str]: ...


@dataclass
class TrainingRunAgreementCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunAgreementRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAgreementRequiredChecksumRule:
    message: str

    def check(self, item: TrainingRunAgreement) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAgreementNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunAgreement) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunAgreementValidator:
    """Runs every rule of a training run agreement."""

    rules: list[TrainingRunAgreementRule]

    def validate(self, item: TrainingRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_agreement_validator() -> TrainingRunAgreementValidator:
    return TrainingRunAgreementValidator(
        rules=[TrainingRunAgreementCodePrefixRule(prefix="OPS"), TrainingRunAgreementRequiredCodeRule(message="training run agreement needs this field"), TrainingRunAgreementRequiredChecksumRule(message="training run agreement needs this field"), TrainingRunAgreementNameLengthRule(max_length=80), TrainingRunAgreementVersionRangeRule(min=16, max=1000)],
    )


class TrainingRunAgreementStore(Protocol):
    """Keeps training run agreements by code."""

    def find(self, code: str) -> TrainingRunAgreement | None: ...

    def save(self, item: TrainingRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunAgreement]: ...


@dataclass
class MemoryTrainingRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunAgreement]
    order: list[str]

    def find(self, code: str) -> TrainingRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunAgreement) -> None:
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

    def list(self) -> list[TrainingRunAgreement]:
        out: list[TrainingRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_agreement_store() -> TrainingRunAgreementStore:
    return MemoryTrainingRunAgreementStore(items={}, order=[])


@dataclass
class CachedTrainingRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunAgreementStore
    entries: dict[str, TrainingRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunAgreement]:
        return self.inner.list()


def new_cached_training_run_agreement_store(
    inner: MemoryTrainingRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunAgreementStore:
    return CachedTrainingRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunAgreementQuery:
    """Selects training run agreements. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunAgreement]) -> list[TrainingRunAgreement]:
        matched: list[TrainingRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_agreements(
    store: TrainingRunAgreementStore,
    query: TrainingRunAgreementQuery,
) -> list[TrainingRunAgreement]:
    return query.apply(store.list())


@dataclass
class TrainingRunAgreementReport:
    """Totals of training run agreements by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_training_run_agreement_report(
    title: str,
    items: list[TrainingRunAgreement],
    clock: Clock,
) -> TrainingRunAgreementReport:
    groups: dict[str, list[TrainingRunAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return TrainingRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunAgreementService:
    """Moves training run agreements through their life cycle and keeps a journal of what it did."""

    store: TrainingRunAgreementStore
    validator: TrainingRunAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_training_run_agreement_service(
    store: TrainingRunAgreementStore,
    clock: Clock,
) -> TrainingRunAgreementService:
    return TrainingRunAgreementService(
        store=store,
        validator=default_training_run_agreement_validator(),
        clock=clock,
        journal=[],
    )


def training_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_training_run_agreement_code(code: str) -> str:
    """Puts a training run agreement code in its canonical TRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRA-"):
        return clean
    return f"TRA-{clean.replace(' ', '-')}"


def classify_training_run_agreement(score: float) -> str:
    """Names the band a training run agreement score falls in."""
    if score < 46.2:
        return "medium"
    if score < 90.5:
        return "critical"
    return "high"
