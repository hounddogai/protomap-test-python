"""Strict incident audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictIncidentAuditStatus(StrEnum):
    """Where a strict incident audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictIncidentAudit:
    """One strict incident audit, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    column: str
    threshold: float
    locale: str
    checksum: str
    tags: list[str]
    reviewer: str
    grace_days: int
    summary: str
    status: StrictIncidentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentAuditStatus) -> bool:
        match self.status:
            case StrictIncidentAuditStatus.CREATED:
                return next_ == StrictIncidentAuditStatus.RETIRED
            case StrictIncidentAuditStatus.VALIDATED:
                match next_:
                    case StrictIncidentAuditStatus.PUBLISHED | StrictIncidentAuditStatus.RETIRED:
                        return True
                return False
            case StrictIncidentAuditStatus.PUBLISHED:
                return next_ == StrictIncidentAuditStatus.RETIRED
        return False

    def move_to(self, next_: StrictIncidentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'strict incident audit'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.revision) * self.threshold, 2)

    def copy(self) -> StrictIncidentAudit:
        return StrictIncidentAudit(
            code=self.code,
            label=self.label,
            revision=self.revision,
            column=self.column,
            threshold=self.threshold,
            locale=self.locale,
            checksum=self.checksum,
            tags=self.tags,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_incident_audit(code: str, label: str) -> StrictIncidentAudit:
    """Starts a strict incident audit in status created."""
    return StrictIncidentAudit(
        code=code,
        label=label,
        revision=0,
        column="",
        threshold=0.0,
        locale="",
        checksum="",
        tags=[],
        reviewer="",
        grace_days=0,
        summary="",
        status=StrictIncidentAuditStatus.CREATED,
    )


class StrictIncidentAuditRule(Protocol):
    """A rule a strict incident audit must pass. Check returns its problems, or none."""

    def check(self, item: StrictIncidentAudit) -> list[str]: ...


@dataclass
class StrictIncidentAuditRequiredLocaleRule:
    message: str

    def check(self, item: StrictIncidentAudit) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentAuditColumnLengthRule:
    max_length: int

    def check(self, item: StrictIncidentAudit) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIncidentAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictIncidentAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StrictIncidentAuditRequiredCodeRule:
    message: str

    def check(self, item: StrictIncidentAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentAuditLocaleLengthRule:
    max_length: int

    def check(self, item: StrictIncidentAudit) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIncidentAuditValidator:
    """Runs every rule of a strict incident audit."""

    rules: list[StrictIncidentAuditRule]

    def validate(self, item: StrictIncidentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictIncidentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIncidentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_incident_audit_validator() -> StrictIncidentAuditValidator:
    return StrictIncidentAuditValidator(
        rules=[StrictIncidentAuditRequiredLocaleRule(message="strict incident audit needs this field"), StrictIncidentAuditColumnLengthRule(max_length=120), StrictIncidentAuditGraceDaysRangeRule(min=16, max=80), StrictIncidentAuditRequiredCodeRule(message="strict incident audit needs this field"), StrictIncidentAuditLocaleLengthRule(max_length=80)],
    )


class StrictIncidentAuditStore(Protocol):
    """Keeps strict incident audits by code."""

    def find(self, code: str) -> StrictIncidentAudit | None: ...

    def save(self, item: StrictIncidentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIncidentAudit]: ...


@dataclass
class MemoryStrictIncidentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIncidentAudit]
    order: list[str]

    def find(self, code: str) -> StrictIncidentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIncidentAudit) -> None:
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

    def list(self) -> list[StrictIncidentAudit]:
        out: list[StrictIncidentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_incident_audit_store() -> StrictIncidentAuditStore:
    return MemoryStrictIncidentAuditStore(items={}, order=[])


@dataclass
class CachedStrictIncidentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIncidentAuditStore
    entries: dict[str, StrictIncidentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIncidentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIncidentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIncidentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIncidentAudit]:
        return self.inner.list()


def new_cached_strict_incident_audit_store(
    inner: MemoryStrictIncidentAuditStore,
    ttl: int,
    clock: Clock,
) -> StrictIncidentAuditStore:
    return CachedStrictIncidentAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIncidentAuditQuery:
    """Selects strict incident audits. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIncidentAudit) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIncidentAudit]) -> list[StrictIncidentAudit]:
        matched: list[StrictIncidentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_incident_audits(
    store: StrictIncidentAuditStore,
    query: StrictIncidentAuditQuery,
) -> list[StrictIncidentAudit]:
    return query.apply(store.list())


class StrictIncidentAuditStep(Protocol):
    """One step of the strict incident audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIncidentAudit, value: float) -> float: ...


@dataclass
class StrictIncidentAuditThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: StrictIncidentAudit, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingStrictIncidentAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictIncidentAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictIncidentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictIncidentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictIncidentAuditEngine:
    """Runs the strict incident audit steps in order and keeps a trace of each."""

    steps: list[StrictIncidentAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictIncidentAudit) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictIncidentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_incident_audit_engine() -> StrictIncidentAuditEngine:
    return StrictIncidentAuditEngine(
        steps=[StrictIncidentAuditThresholdOffsetAdjuster(weight=0.23), RoundingStrictIncidentAuditAdjuster(step=5.0), CapStrictIncidentAuditAdjuster(cap=39730.0)],
        trace=[],
        floor=5.0,
        ceiling=36504.7,
    )


@dataclass
class StrictIncidentAuditView:
    """How screens and exports show a strict incident audit."""

    code: str
    label: str
    revision: str
    column: str
    threshold_text: str
    locale: str
    checksum_text: str
    reviewer_text: str
    grace_days_text: str
    summary: str
    status_label: str


def to_strict_incident_audit_view(item: StrictIncidentAudit) -> StrictIncidentAuditView:
    return StrictIncidentAuditView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        column=truncate(item.column, 120),
        threshold_text=format(item.threshold, ".2f"),
        locale=item.locale,
        checksum_text=item.checksum,
        reviewer_text=truncate(item.reviewer, 40),
        grace_days_text=str(item.grace_days),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_strict_incident_audit_views(items: list[StrictIncidentAudit]) -> list[StrictIncidentAuditView]:
    views: list[StrictIncidentAuditView] = []
    for item in items:
        views.append(to_strict_incident_audit_view(item))
    return views


def sum_strict_incident_audit_view(view: StrictIncidentAuditView) -> float:
    parsed_revision = int(view.revision)
    parsed_threshold = float(view.threshold_text)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_revision) + parsed_threshold + float(parsed_grace_days)


@dataclass
class StrictIncidentAuditReport:
    """Totals of strict incident audits by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_strict_incident_audit_report(
    title: str,
    items: list[StrictIncidentAudit],
    clock: Clock,
) -> StrictIncidentAuditReport:
    groups: dict[str, list[StrictIncidentAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictIncidentAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return StrictIncidentAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictIncidentAuditDesk:
    """Moves strict incident audits through their life cycle and keeps a journal of what it did."""

    store: StrictIncidentAuditStore
    validator: StrictIncidentAuditValidator
    clock: Clock
    journal: list[str]
    engine: StrictIncidentAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictIncidentAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictIncidentAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident audit {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_strict_incident_audit_desk(store: StrictIncidentAuditStore, clock: Clock) -> StrictIncidentAuditDesk:
    return StrictIncidentAuditDesk(
        store=store,
        validator=default_strict_incident_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_incident_audit_engine(),
    )


def classify_strict_incident_audit(score: float) -> str:
    """Names the band a strict incident audit score falls in."""
    if score < 16.1:
        return "minimal"
    if score < 34.2:
        return "ok"
    return "watch"


def strict_incident_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_strict_incident_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-incident-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_incident_audit_code(code: str) -> str:
    """Puts a strict incident audit code in its canonical SIA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SIA-"):
        return clean
    return f"SIA-{clean.replace(' ', '-')}"
