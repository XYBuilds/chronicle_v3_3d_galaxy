"""Shared PostgREST retry helpers for release cron scripts (statement timeout 57014)."""
from __future__ import annotations

import os
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")

MAX_FETCH_RETRIES = max(1, int(os.environ.get("GALAXY_SUPABASE_FETCH_RETRIES", os.environ.get("GALAXY_EXPORT_FETCH_RETRIES", "5"))))
FETCH_RETRY_BASE_SEC = max(0.25, float(os.environ.get("GALAXY_SUPABASE_FETCH_RETRY_BASE_SEC", os.environ.get("GALAXY_EXPORT_FETCH_RETRY_BASE_SEC", "2.0"))))


def is_retriable_supabase_error(exc: BaseException) -> bool:
    """True for Postgres statement timeout (57014) and similar transient PostgREST failures."""
    try:
        from postgrest.exceptions import APIError
    except ImportError:
        return False
    if not isinstance(exc, APIError):
        return False
    code = str(getattr(exc, "code", "") or "")
    msg = str(getattr(exc, "message", "") or exc.args[0] if exc.args else "").lower()
    return code == "57014" or "statement timeout" in msg or "canceling statement" in msg


def supabase_execute_with_retry(call: Callable[[], T], *, label: str, log_prefix: str = "P18.4") -> T:
    last: BaseException | None = None
    for attempt in range(1, MAX_FETCH_RETRIES + 1):
        try:
            return call()
        except Exception as e:
            if not is_retriable_supabase_error(e) or attempt >= MAX_FETCH_RETRIES:
                raise
            last = e
            delay = FETCH_RETRY_BASE_SEC * (2 ** (attempt - 1))
            print(
                f"[{log_prefix}] {label} retriable ({attempt}/{MAX_FETCH_RETRIES}): "
                f"{e!s}; sleep {delay:.1f}s",
                flush=True,
            )
            time.sleep(delay)
    raise AssertionError(f"{label}: retry loop exhausted") from last


def fetch_by_id(
    client: Any, table: str, *, page_size: int, columns: str = "*", key: str = "id",
    after: int | None = None, count: int | None = None,
) -> list[dict[str, Any]]:
    """Scan immutable primary keys. A short page may reflect a server-side cap."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    rows: list[dict[str, Any]] = []
    while count is None or len(rows) < count:
        limit = page_size if count is None else min(page_size, count - len(rows))

        def read_page() -> Any:
            query = client.table(table).select(columns)
            if after is not None:
                query = query.gt(key, after)
            return query.order(key, desc=False).limit(limit).execute()

        page = supabase_execute_with_retry(read_page, label=f"{table} after {after} limit {limit}").data
        if not page:
            if count is not None:
                raise ValueError(f"{table}: expected {count} rows, got {len(rows)}")
            break
        for row in page:
            current = int(row[key])
            if after is not None and current <= after:
                raise ValueError(f"{table}: expected strictly increasing {key}")
            after = current
        rows.extend(page)
    return rows
