"""Classification targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationTargetStatus(StrEnum):
    """Where a classification target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationTarget:
    """A classification target as the classification team keeps it."""

    code: str
    title: str
    partition: str
    grace_days: int
    watermark: int
    status: ClassificationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationTargetStatus) -> bool:
        match self.status:
            case ClassificationTargetStatus.NEW:
                match next_:
                    case ClassificationTargetStatus.FAILED:
                        return True
                return False
            case ClassificationTargetStatus.QUEUED:
                return next_ == ClassificationTargetStatus.RUNNING or next_ == ClassificationTargetStatus.FAILED
            case ClassificationTargetStatus.RUNNING:
                match next_:
                    case ClassificationTargetStatus.DONE:
                        return True
                return False
            case ClassificationTargetStatus.DONE:
                return next_ == ClassificationTargetStatus.FAILED
        return False

    def move_to(self, next_: ClassificationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.watermark) - float(self.grace_days), 2)

    def copy(self) -> ClassificationTarget:
        return ClassificationTarget(
            code=self.code,
            title=self.title,
            partition=self.partition,
            grace_days=self.grace_days,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_target(code: str, title: str) -> ClassificationTarget:
    """Starts a classification target in status new."""
    return ClassificationTarget(
        code=code,
        title=title,
        partition="",
        grace_days=0,
        watermark=0,
        status=ClassificationTargetStatus.NEW,
    )


class ClassificationTargetRule(Protocol):
    """A rule a classification target must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationTarget) -> list[str]: ...


@dataclass
class ClassificationTargetRequiredTitleRule:
    message: str

    def check(self, item: ClassificationTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationTargetGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationTarget) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ClassificationTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationTarget) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ClassificationTargetRequiredPartitionRule:
    message: str

    def check(self, item: ClassificationTarget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationTargetValidator:
    """Runs every rule of a classification target."""

    rules: list[ClassificationTargetRule]

    def validate(self, item: ClassificationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_target_validator() -> ClassificationTargetValidator:
    return ClassificationTargetValidator(
        rules=[ClassificationTargetRequiredTitleRule(message="classification target needs a value"), ClassificationTargetGraceDaysRangeRule(min=32, max=86400), ClassificationTargetWatermarkRangeRule(min=64, max=3600), ClassificationTargetRequiredPartitionRule(message="classification target needs a value")],
    )


class ClassificationTargetStore(Protocol):
    """Keeps classification targets by code."""

    def find(self, code: str) -> ClassificationTarget | None: ...

    def save(self, item: ClassificationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationTarget]: ...


@dataclass
class MemoryClassificationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationTarget]
    order: list[str]

    def find(self, code: str) -> ClassificationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationTarget) -> None:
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

    def list(self) -> list[ClassificationTarget]:
        out: list[ClassificationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_target_store() -> ClassificationTargetStore:
    return MemoryClassificationTargetStore(items={}, order=[])


@dataclass
class CachedClassificationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationTargetStore
    entries: dict[str, ClassificationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationTarget]:
        return self.inner.list()


def new_cached_classification_target_store(
    inner: MemoryClassificationTargetStore,
    ttl: int,
    clock: Clock,
) -> ClassificationTargetStore:
    return CachedClassificationTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationTargetQuery:
    """Selects classification targets. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationTarget]) -> list[ClassificationTarget]:
        matched: list[ClassificationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_targets(
    store: ClassificationTargetStore,
    query: ClassificationTargetQuery,
) -> list[ClassificationTarget]:
    return query.apply(store.list())


@dataclass
class ClassificationTargetView:
    """How screens and exports show a classification target."""

    code_text: str
    title: str
    partition: str
    grace_days: str
    watermark: str
    status_label: str


def to_classification_target_view(item: ClassificationTarget) -> ClassificationTargetView:
    return ClassificationTargetView(
        code_text=truncate(item.code, 80),
        title=item.title,
        partition=item.partition,
        grace_days=str(item.grace_days),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_classification_target_views(items: list[ClassificationTarget]) -> list[ClassificationTargetView]:
    views: list[ClassificationTargetView] = []
    for item in items:
        views.append(to_classification_target_view(item))
    return views


def sum_classification_target_view(view: ClassificationTargetView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_watermark = int(view.watermark)
    return float(parsed_grace_days) + float(parsed_watermark)


@dataclass
class ClassificationTargetReport:
    """Totals of classification targets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_classification_target_report(
    title: str,
    items: list[ClassificationTarget],
    clock: Clock,
) -> ClassificationTargetReport:
    groups: dict[str, list[ClassificationTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ClassificationTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationTargetService:
    """Moves classification targets through their life cycle and keeps a journal of what it did."""

    store: ClassificationTargetStore
    validator: ClassificationTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_classification_target_service(
    store: ClassificationTargetStore,
    clock: Clock,
) -> ClassificationTargetService:
    return ClassificationTargetService(
        store=store,
        validator=default_classification_target_validator(),
        clock=clock,
        journal=[],
    )


def classification_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27577.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_classification_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_classification_target_code(code: str) -> str:
    """Puts a classification target code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"


def classify_classification_target(score: float) -> str:
    """Names the band a classification target score falls in."""
    if score < 19.0:
        return "elevated"
    if score < 57.1:
        return "watch"
    if score < 88.5:
        return "low"
    return "minimal"
