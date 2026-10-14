"""Access request templates: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestTemplateStatus(StrEnum):
    """Where a access request template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestTemplate:
    """One access request template, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    checksum: str
    margin: float
    status: AccessRequestTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestTemplateStatus) -> bool:
        match self.status:
            case AccessRequestTemplateStatus.OPEN:
                match next_:
                    case AccessRequestTemplateStatus.IN_REVIEW | AccessRequestTemplateStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestTemplateStatus.IN_REVIEW:
                return next_ == AccessRequestTemplateStatus.RESOLVED
            case AccessRequestTemplateStatus.RESOLVED:
                return next_ == AccessRequestTemplateStatus.ARCHIVED
            case AccessRequestTemplateStatus.REOPENED:
                match next_:
                    case AccessRequestTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.margin + float(self.schema_version), 2)

    def copy(self) -> AccessRequestTemplate:
        return AccessRequestTemplate(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            checksum=self.checksum,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_template(code: str, label: str) -> AccessRequestTemplate:
    """Starts a access request template in status open."""
    return AccessRequestTemplate(
        code=code,
        label=label,
        schema_version=0,
        checksum="",
        margin=0.0,
        status=AccessRequestTemplateStatus.OPEN,
    )


class AccessRequestTemplateRule(Protocol):
    """A rule a access request template must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestTemplate) -> list[str]: ...


@dataclass
class AccessRequestTemplateAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AccessRequestTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class AccessRequestTemplateChecksumLengthRule:
    max_length: int

    def check(self, item: AccessRequestTemplate) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestTemplate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestTemplateCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestTemplateValidator:
    """Runs every rule of a access request template."""

    rules: list[AccessRequestTemplateRule]

    def validate(self, item: AccessRequestTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_template_validator() -> AccessRequestTemplateValidator:
    return AccessRequestTemplateValidator(
        rules=[AccessRequestTemplateAllowedLabelRule(allowed=["rolling", "regional"]), AccessRequestTemplateChecksumLengthRule(max_length=120), AccessRequestTemplateSchemaVersionRangeRule(min=255, max=1000), AccessRequestTemplateCodeLengthRule(max_length=1000)],
    )


class AccessRequestTemplateStore(Protocol):
    """Keeps access request templates by code."""

    def find(self, code: str) -> AccessRequestTemplate | None: ...

    def save(self, item: AccessRequestTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestTemplate]: ...


@dataclass
class MemoryAccessRequestTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestTemplate]
    order: list[str]

    def find(self, code: str) -> AccessRequestTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestTemplate) -> None:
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

    def list(self) -> list[AccessRequestTemplate]:
        out: list[AccessRequestTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_template_store() -> AccessRequestTemplateStore:
    return MemoryAccessRequestTemplateStore(items={}, order=[])


@dataclass
class CachedAccessRequestTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestTemplateStore
    entries: dict[str, AccessRequestTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestTemplate]:
        return self.inner.list()


def new_cached_access_request_template_store(
    inner: MemoryAccessRequestTemplateStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestTemplateStore:
    return CachedAccessRequestTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestTemplateQuery:
    """Selects access request templates. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestTemplate]) -> list[AccessRequestTemplate]:
        matched: list[AccessRequestTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_templates(
    store: AccessRequestTemplateStore,
    query: AccessRequestTemplateQuery,
) -> list[AccessRequestTemplate]:
    return query.apply(store.list())


class AccessRequestTemplateFactor(Protocol):
    """One step of the access request template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestTemplate, value: float) -> float: ...


@dataclass
class FlaggedAccessRequestTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestTemplateSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumAccessRequestTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAccessRequestTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAccessRequestTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAccessRequestTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestTemplateEngine:
    """Runs the access request template steps in order and keeps a trace of each."""

    steps: list[AccessRequestTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestTemplate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AccessRequestTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_template_engine(flags: Registry) -> AccessRequestTemplateEngine:
    return AccessRequestTemplateEngine(
        steps=[FlaggedAccessRequestTemplateAdjuster(flags=flags, flag="access-request-template-batched", percent=-4.0), AccessRequestTemplateSchemaVersionOffsetAdjuster(weight=0.64), MinimumAccessRequestTemplateAdjuster(minimum=24.8), CapAccessRequestTemplateAdjuster(cap=5085.0), TieredAccessRequestTemplateAdjuster(bounds=[56.0, 9291.0, 9948.0], rates=[0.99, 1.18, 0.93]), PercentAccessRequestTemplateAdjuster(percent=20.9)],
        trace=[],
        floor=1.2,
        ceiling=67224.5,
    )


@dataclass
class AccessRequestTemplateView:
    """How screens and exports show a access request template."""

    code_text: str
    label: str
    schema_version_text: str
    checksum: str
    margin: str
    status_label: str


def to_access_request_template_view(item: AccessRequestTemplate) -> AccessRequestTemplateView:
    return AccessRequestTemplateView(
        code_text=item.code,
        label=truncate(item.label, 120),
        schema_version_text=str(item.schema_version),
        checksum=item.checksum,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_template_views(items: list[AccessRequestTemplate]) -> list[AccessRequestTemplateView]:
    views: list[AccessRequestTemplateView] = []
    for item in items:
        views.append(to_access_request_template_view(item))
    return views


def sum_access_request_template_view(view: AccessRequestTemplateView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_margin = float(view.margin)
    return float(parsed_schema_version) + parsed_margin


@dataclass
class AccessRequestTemplateReport:
    """Totals of access request templates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_access_request_template_report(
    title: str,
    items: list[AccessRequestTemplate],
    clock: Clock,
) -> AccessRequestTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestTemplateManager:
    """Moves access request templates through their life cycle and keeps a journal of what it did."""

    store: AccessRequestTemplateStore
    validator: AccessRequestTemplateValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request template {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_access_request_template_manager(
    store: AccessRequestTemplateStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestTemplateManager:
    return AccessRequestTemplateManager(
        store=store,
        validator=default_access_request_template_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_template_engine(flags),
    )


def access_request_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_access_request_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_access_request_template(score: float) -> str:
    """Names the band a access request template score falls in."""
    if score < 29.5:
        return "minimal"
    if score < 70.4:
        return "watch"
    if score < 96.6:
        return "elevated"
    return "critical"


def access_request_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67276.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67276.0:
            break
        spent += amount
        accepted += 1
    return accepted
