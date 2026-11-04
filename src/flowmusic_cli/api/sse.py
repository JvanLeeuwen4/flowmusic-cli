"""Minimal Server-Sent-Events parser for ``/messages/{job_id}/stream``."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any


@dataclass
class SSEEvent:
    event: str
    data: Any
    id: str | None = None


def parse_sse(lines: Iterable[str]) -> Iterator[SSEEvent]:
    event, data_lines, ev_id = "message", [], None
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if data_lines:
                text = "\n".join(data_lines)
                try:
                    data = json.loads(text)
                except ValueError:
                    data = text
                yield SSEEvent(event=event, data=data, id=ev_id)
            event, data_lines = "message", []
            continue
        if line.startswith(":"):
            continue  # keep-alive comment (": ping - ...")
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data_lines.append(value)
        elif field == "id":
            ev_id = value
    if data_lines:
        text = "\n".join(data_lines)
        try:
            data = json.loads(text)
        except ValueError:
            data = text
        yield SSEEvent(event=event, data=data, id=ev_id)
