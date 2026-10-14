"""Plain-text and CSV tables for reports."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Table:
    title: str
    headers: list[str]
    rows: list[list[str]]

    def add_row(self, cells: list[str]) -> None:
        if len(cells) != len(self.headers):
            raise ValueError(f"row has {len(cells)} cells, table {self.title} has {len(self.headers)} columns")
        self.rows.append(cells)

    def widths(self) -> list[int]:
        widths: list[int] = []
        for header in self.headers:
            widths.append(len(header))
        for row in self.rows:
            for i in range(len(row)):
                if len(row[i]) > widths[i]:
                    widths[i] = len(row[i])
        return widths

    def render(self) -> str:
        widths = self.widths()
        lines = [self.title]
        head: list[str] = []
        for i in range(len(self.headers)):
            head.append(self.headers[i].ljust(widths[i], " "))
        lines.append(" | ".join(head))
        for row in self.rows:
            padded: list[str] = []
            for i in range(len(row)):
                padded.append(row[i].ljust(widths[i], " "))
            lines.append(" | ".join(padded))
        return "\n".join(lines)

    def csv(self) -> str:
        lines = [",".join(self.headers)]
        for row in self.rows:
            lines.append(",".join(row))
        return "\n".join(lines)


def new_table(title: str, headers: list[str]) -> Table:
    return Table(title=title, headers=headers, rows=[])
