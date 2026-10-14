"""Parameter audits: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterAuditStatus(StrEnum):
    """Where a parameter audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterAudit:
    """One parameter audit, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    drift: float
    contact_email: str
    name: str
    priority: int
    status: ParameterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterAuditStatus) -> bool:
        match self.status:
            case ParameterAuditStatus.DRAFT:
                return next_ == ParameterAuditStatus.SUSPENDED
            case ParameterAuditStatus.PENDING:
                return next_ == ParameterAuditStatus.SUSPENDED or next_ == ParameterAuditStatus.CLOSED
            case ParameterAuditStatus.ACTIVE:
                return next_ == ParameterAuditStatus.SUSPENDED or next_ == ParameterAuditStatus.CLOSED
            case ParameterAuditStatus.SUSPENDED:
                match next_:
                    case ParameterAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.priority) + self.score, 2)

    def copy(self) -> ParameterAudit:
        return ParameterAudit(
            code=self.code,
            title=self.title,
            score=self.score,
            drift=self.drift,
            contact_email=self.contact_email,
            name=self.name,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_audit(code: str, title: str) -> ParameterAudit:
    """Starts a parameter audit in status draft."""
    return ParameterAudit(
        code=code,
        title=title,
        score=0.0,
        drift=0.0,
        contact_email="",
        name="",
        priority=0,
        status=ParameterAuditStatus.DRAFT,
    )


class ParameterAuditRule(Protocol):
    """A rule a parameter audit must pass. Check returns its problems, or none."""

    def check(self, item: ParameterAudit) -> list[str]: ...


@dataclass
class ParameterAuditScoreRangeRule:
    min: float
    max: float

    def check(self, item: ParameterAudit) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ParameterAuditContactEmailLengthRule:
    max_length: int

    def check(self, item: ParameterAudit) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: ParameterAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterAuditPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ParameterAudit) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterAuditValidator:
    """Runs every rule of a parameter audit."""

    rules: list[ParameterAuditRule]

    def validate(self, item: ParameterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_audit_validator() -> ParameterAuditValidator:
    return ParameterAuditValidator(
        rules=[ParameterAuditScoreRangeRule(min=3.2, max=649.0), ParameterAuditContactEmailLengthRule(max_length=1000), ParameterAuditDriftRangeRule(min=6.4, max=108.3), ParameterAuditPriorityRangeRule(min=64, max=3600)],
    )


class ParameterAuditStore(Protocol):
    """Keeps parameter audits by code."""

    def find(self, code: str) -> ParameterAudit | None: ...

    def save(self, item: ParameterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterAudit]: ...


@dataclass
class MemoryParameterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterAudit]
    order: list[str]

    def find(self, code: str) -> ParameterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterAudit) -> None:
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

    def list(self) -> list[ParameterAudit]:
        out: list[ParameterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_audit_store() -> ParameterAuditStore:
    return MemoryParameterAuditStore(items={}, order=[])


@dataclass
class CachedParameterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterAuditStore
    entries: dict[str, ParameterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterAudit]:
        return self.inner.list()


def new_cached_parameter_audit_store(
    inner: MemoryParameterAuditStore,
    ttl: int,
    clock: Clock,
) -> ParameterAuditStore:
    return CachedParameterAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterAuditQuery:
    """Selects parameter audits. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterAudit]) -> list[ParameterAudit]:
        matched: list[ParameterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_audits(store: ParameterAuditStore, query: ParameterAuditQuery) -> list[ParameterAudit]:
    return query.apply(store.list())


class ParameterAuditFactor(Protocol):
    """One step of the parameter audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterAudit, value: float) -> float: ...


@dataclass
class ParameterAuditDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ParameterAudit, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumParameterAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentParameterAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedParameterAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterAuditEngine:
    """Runs the parameter audit steps in order and keeps a trace of each."""

    steps: list[ParameterAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ParameterAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_parameter_audit_engine(flags: Registry) -> ParameterAuditEngine:
    return ParameterAuditEngine(
        steps=[ParameterAuditDriftOffsetAdjuster(weight=0.7), MinimumParameterAuditAdjuster(minimum=46.7), PercentParameterAuditAdjuster(percent=18.4), FlaggedParameterAuditAdjuster(flags=flags, flag="parameter-audit-strict", percent=-0.4)],
        trace=[],
        floor=3.0,
        ceiling=81516.7,
    )


@dataclass
class ParameterAuditView:
    """How screens and exports show a parameter audit."""

    code: str
    title_text: str
    score: str
    drift: str
    contact_email: str
    name_text: str
    priority: str
    status_label: str


def to_parameter_audit_view(item: ParameterAudit) -> ParameterAuditView:
    return ParameterAuditView(
        code=item.code,
        title_text=item.title,
        score=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        name_text=item.name,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_audit_views(items: list[ParameterAudit]) -> list[ParameterAuditView]:
    views: list[ParameterAuditView] = []
    for item in items:
        views.append(to_parameter_audit_view(item))
    return views


def sum_parameter_audit_view(view: ParameterAuditView) -> float:
    parsed_score = float(view.score)
    parsed_drift = float(view.drift)
    parsed_priority = int(view.priority)
    return parsed_score + parsed_drift + float(parsed_priority)


@dataclass
class ParameterAuditReport:
    """Totals of parameter audits by title."""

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


def build_parameter_audit_report(title: str, items: list[ParameterAudit], clock: Clock) -> ParameterAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ParameterAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterAuditDesk:
    """Moves parameter audits through their life cycle and keeps a journal of what it did."""

    store: ParameterAuditStore
    validator: ParameterAuditValidator
    clock: Clock
    journal: list[str]
    engine: ParameterAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter audit {code} not found")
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


def new_parameter_audit_desk(store: ParameterAuditStore, clock: Clock, flags: Registry) -> ParameterAuditDesk:
    return ParameterAuditDesk(
        store=store,
        validator=default_parameter_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_audit_engine(flags),
    )


def classify_parameter_audit(score: float) -> str:
    """Names the band a parameter audit score falls in."""
    if score < 37.5:
        return "elevated"
    if score < 55.6:
        return "watch"
    if score < 73.0:
        return "high"
    return "minimal"


def normalize_parameter_audit_code(code: str) -> str:
    """Puts a parameter audit code in its canonical PA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PA-"):
        return clean
    return f"PA-{clean.replace(' ', '-')}"


def parameter_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
