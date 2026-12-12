#!/usr/bin/env python3
"""P18.4: export_from_supabase retry helpers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from cron.supabase_retry import (  # noqa: E402
    fetch_by_id,
    is_retriable_supabase_error,
    supabase_execute_with_retry,
)


class TestCursorPages(unittest.TestCase):
    def setUp(self) -> None:
        self.client = mock.Mock()
        self.query = self.client.table.return_value.select.return_value
        self.query.gt.return_value = self.query.order.return_value = self.query.limit.return_value = self.query

    def test_shard_stops_at_requested_count_with_custom_key(self) -> None:
        self.query.execute.side_effect = [
            mock.Mock(data=[{"movie_id": 14}, {"movie_id": 19}]),
            mock.Mock(data=[{"movie_id": 32}]),
        ]
        rows = fetch_by_id(self.client, "anchors", key="movie_id", page_size=2, after=4, count=3)
        self.assertEqual([r["movie_id"] for r in rows], [14, 19, 32])
        self.assertEqual(self.query.gt.call_args_list, [mock.call("movie_id", 4), mock.call("movie_id", 19)])
        self.assertEqual(self.query.limit.call_args_list, [mock.call(2), mock.call(1)])

    def test_incomplete_shard_fails_closed(self) -> None:
        self.query.execute.return_value.data = []
        with self.assertRaisesRegex(ValueError, "expected 5 rows"):
            fetch_by_id(self.client, "movies", page_size=2, count=5)

    def test_non_advancing_key_fails_closed(self) -> None:
        self.query.execute.return_value.data = [{"id": 2}, {"id": 2}]
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            fetch_by_id(self.client, "movies", page_size=2)


class TestRetriableSupabaseError(unittest.TestCase):
    def test_statement_timeout_code(self) -> None:
        from postgrest.exceptions import APIError

        err = APIError({"message": "canceling statement due to statement timeout", "code": "57014"})
        self.assertTrue(is_retriable_supabase_error(err))

    def test_non_retriable(self) -> None:
        from postgrest.exceptions import APIError

        err = APIError({"message": "permission denied", "code": "42501"})
        self.assertFalse(is_retriable_supabase_error(err))

    def test_generic_exception(self) -> None:
        self.assertFalse(is_retriable_supabase_error(RuntimeError("boom")))


class TestSupabaseExecuteWithRetry(unittest.TestCase):
    def test_succeeds_first_try(self) -> None:
        calls = {"n": 0}

        def ok() -> str:
            calls["n"] += 1
            return "ok"

        self.assertEqual(supabase_execute_with_retry(ok, label="t"), "ok")
        self.assertEqual(calls["n"], 1)

    def test_retries_then_succeeds(self) -> None:
        from postgrest.exceptions import APIError

        err = APIError({"message": "canceling statement due to statement timeout", "code": "57014"})
        calls = {"n": 0}

        def flaky() -> str:
            calls["n"] += 1
            if calls["n"] < 3:
                raise err
            return "ok"

        with mock.patch("cron.supabase_retry.time.sleep"):
            self.assertEqual(supabase_execute_with_retry(flaky, label="t"), "ok")
        self.assertEqual(calls["n"], 3)


if __name__ == "__main__":
    unittest.main()
