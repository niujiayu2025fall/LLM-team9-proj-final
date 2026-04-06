"""
Unit tests for Phase 1: SessionManager, BaseAction/dispatch, and all action handlers.
Run with: pytest tests/test_actions.py -v
"""

import os
import sys
import tempfile
import pytest


def _safe_unlink(path: str) -> None:
    """Delete a file, ignoring errors (Windows file-lock on cleanup)."""
    try:
        os.unlink(path)
    except OSError:
        pass

# Ensure project root is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from state.session_manager import SessionManager, Session, Message
from actions.base import dispatch, ActionResponse
from actions.refund_handler import RefundHandler, _parse_date
from actions.sale_report import SaleReport, _format_table
from actions.recommendation import Recommendation, mock_search


# ===========================================================================
# SessionManager Tests
# ===========================================================================

class TestSessionManager:
    def setup_method(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.sm = SessionManager(db_path=self.tmp.name)

    def teardown_method(self):
        _safe_unlink(self.tmp.name)

    def test_create_session_generates_id(self):
        s = self.sm.create_session()
        assert s.session_id
        assert len(s.history) == 0
        assert s.action_state == {}

    def test_create_session_with_explicit_id(self):
        s = self.sm.create_session("test-123")
        assert s.session_id == "test-123"

    def test_create_session_idempotent(self):
        s1 = self.sm.create_session("dup")
        s2 = self.sm.create_session("dup")
        assert s1 is s2

    def test_get_session_returns_none_for_unknown(self):
        assert self.sm.get_session("nonexistent") is None

    def test_get_or_create(self):
        s = self.sm.get_or_create("abc")
        assert s.session_id == "abc"
        s2 = self.sm.get_or_create("abc")
        assert s is s2

    def test_append_message(self):
        self.sm.create_session("m1")
        self.sm.append_message("m1", "user", "hello")
        self.sm.append_message("m1", "assistant", "hi there")
        s = self.sm.get_session("m1")
        assert len(s.history) == 2
        assert s.history[0].role == "user"
        assert s.history[1].content == "hi there"

    def test_update_session_action_state(self):
        self.sm.create_session("s2")
        self.sm.update_session("s2", {"refund": {"step": 2, "game_name": "Rust"}})
        s = self.sm.get_session("s2")
        assert s.action_state["refund"]["step"] == 2

    def test_persistence_across_restart(self):
        self.sm.create_session("persist")
        self.sm.append_message("persist", "user", "test message")
        self.sm.update_session("persist", {"foo": "bar"})

        # New instance reads same DB
        sm2 = SessionManager(db_path=self.tmp.name)
        s = sm2.get_session("persist")
        assert s is not None
        assert s.history[0].content == "test message"
        assert s.action_state["foo"] == "bar"

    def test_delete_session(self):
        self.sm.create_session("del")
        self.sm.delete_session("del")
        assert self.sm.get_session("del") is None

    def test_require_raises_on_missing(self):
        with pytest.raises(KeyError, match="not found"):
            self.sm.update_session("missing-id", {})

    def test_list_sessions(self):
        self.sm.create_session("a")
        self.sm.create_session("b")
        ids = self.sm.list_sessions()
        assert "a" in ids and "b" in ids


# ===========================================================================
# Dispatch Tests
# ===========================================================================

class TestDispatch:
    def setup_method(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        sm = SessionManager(db_path=self.db_path)
        self.session = sm.create_session("dispatch-test")

    def teardown_method(self):
        _safe_unlink(self.db_path)

    def test_out_of_scope_returns_graceful_message(self):
        resp = dispatch("out_of_scope", {}, self.session)
        assert not resp.success
        assert "refund" in resp.message.lower() or "help" in resp.message.lower()

    def test_unknown_intent_returns_graceful_message(self):
        resp = dispatch("hack_steam", {}, self.session)
        assert not resp.success

    def test_dispatch_refund_returns_action_response(self):
        resp = dispatch("refund_request", {}, self.session)
        assert isinstance(resp, ActionResponse)
        assert resp.action == "refund_request"

    def test_dispatch_sale_report(self):
        resp = dispatch("sale_report", {"game_names": ["Elden Ring"]}, self.session)
        assert isinstance(resp, ActionResponse)

    def test_dispatch_game_recommendation(self):
        resp = dispatch("game_recommendation", {"query": "RPG"}, self.session)
        assert isinstance(resp, ActionResponse)


# ===========================================================================
# RefundHandler Tests
# ===========================================================================

class TestRefundHandler:
    def _make_session(self, db_path):
        sm = SessionManager(db_path=db_path)
        return sm.create_session("refund-test")

    def setup_method(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        self.handler = RefundHandler()

    def teardown_method(self):
        _safe_unlink(self.db_path)

    def test_step0_asks_for_game_name(self):
        session = self._make_session(self.db_path)
        resp = self.handler.execute({"user_input": ""}, session)
        assert resp.needs_more_input
        assert "game" in resp.message.lower()

    def test_full_eligible_flow(self):
        from datetime import date, timedelta
        session = self._make_session(self.db_path)

        # Step 0: start
        self.handler.execute({"user_input": ""}, session)
        # Step 0 -> provide game name
        self.handler.execute({"user_input": "Rust"}, session)
        # Step 1 -> provide purchase date (yesterday = within 14 days)
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.handler.execute({"user_input": yesterday}, session)
        # Step 2 -> provide hours (under 2)
        self.handler.execute({"user_input": "0.5"}, session)
        # Step 3 -> reason
        self.handler.execute({"user_input": "Game doesn't run on my PC"}, session)
        # Step 4 -> skip order ID -> final evaluation
        resp = self.handler.execute({"user_input": "skip"}, session)

        assert resp.success
        assert "REFUND-" in resp.message
        assert resp.data["eligible"] is True

    def test_full_ineligible_flow_too_many_hours(self):
        from datetime import date, timedelta
        session = self._make_session(self.db_path)

        self.handler.execute({"user_input": ""}, session)
        self.handler.execute({"user_input": "Cyberpunk 2077"}, session)
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.handler.execute({"user_input": yesterday}, session)
        self.handler.execute({"user_input": "5"}, session)   # 5 hours > 2
        self.handler.execute({"user_input": "Not as advertised"}, session)
        resp = self.handler.execute({"user_input": "skip"}, session)

        assert not resp.success
        assert resp.data["eligible"] is False
        assert any("hours" in r for r in resp.data["denial_reasons"])

    def test_full_ineligible_flow_too_old(self):
        from datetime import date, timedelta
        session = self._make_session(self.db_path)

        self.handler.execute({"user_input": ""}, session)
        self.handler.execute({"user_input": "Stardew Valley"}, session)
        old_date = (date.today() - timedelta(days=30)).isoformat()
        self.handler.execute({"user_input": old_date}, session)
        self.handler.execute({"user_input": "0.5"}, session)
        self.handler.execute({"user_input": "Changed my mind"}, session)
        resp = self.handler.execute({"user_input": "skip"}, session)

        assert not resp.success
        assert any("days" in r for r in resp.data["denial_reasons"])

    def test_invalid_date_retries(self):
        session = self._make_session(self.db_path)
        self.handler.execute({"user_input": ""}, session)
        self.handler.execute({"user_input": "Dota 2"}, session)
        resp = self.handler.execute({"user_input": "not-a-date"}, session)
        assert not resp.success
        assert resp.needs_more_input

    def test_invalid_hours_retries(self):
        from datetime import date, timedelta
        session = self._make_session(self.db_path)
        self.handler.execute({"user_input": ""}, session)
        self.handler.execute({"user_input": "Elden Ring"}, session)
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.handler.execute({"user_input": yesterday}, session)
        resp = self.handler.execute({"user_input": "many hours"}, session)
        assert not resp.success
        assert resp.needs_more_input


class TestParseDate:
    def test_iso_format(self):
        d = _parse_date("2026-03-15")
        assert d is not None
        assert d.year == 2026

    def test_us_format(self):
        d = _parse_date("03/15/2026")
        assert d is not None

    def test_invalid(self):
        assert _parse_date("yesterday") is None
        assert _parse_date("") is None


# ===========================================================================
# SaleReport Tests
# ===========================================================================

class TestSaleReport:
    def setup_method(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        sm = SessionManager(db_path=self.db_path)
        self.session = sm.create_session("sale-test")
        self.handler = SaleReport()

    def teardown_method(self):
        _safe_unlink(self.db_path)

    def test_known_game_returns_data(self):
        resp = self.handler.execute({"game_names": ["Elden Ring"]}, self.session)
        assert resp.success
        assert "Elden Ring" in resp.message

    def test_discounted_game_shows_discount(self):
        resp = self.handler.execute({"game_names": ["Elden Ring"]}, self.session)
        assert "-33%" in resp.message or "33" in resp.message

    def test_free_game_shows_free(self):
        resp = self.handler.execute({"game_names": ["Counter-Strike 2"]}, self.session)
        assert resp.success
        assert "Free" in resp.message

    def test_unknown_game_graceful_failure(self):
        resp = self.handler.execute({"game_names": ["Totally Fake Game 9999"]}, self.session)
        assert not resp.success
        assert "Totally Fake Game 9999" in resp.message or len(resp.data.get("not_found", [])) > 0

    def test_empty_input_asks_for_games(self):
        resp = self.handler.execute({}, self.session)
        assert not resp.success
        assert resp.needs_more_input

    def test_multiple_games(self):
        resp = self.handler.execute(
            {"game_names": ["Cyberpunk 2077", "Stardew Valley"]}, self.session
        )
        assert resp.success
        assert len(resp.data["results"]) >= 2

    def test_format_table_empty(self):
        result = _format_table([])
        assert "No sale" in result


# ===========================================================================
# Recommendation Tests
# ===========================================================================

class TestRecommendation:
    def setup_method(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        sm = SessionManager(db_path=self.db_path)
        self.session = sm.create_session("rec-test")
        self.handler = Recommendation()

    def teardown_method(self):
        _safe_unlink(self.db_path)

    def test_rpg_query_returns_results(self):
        resp = self.handler.execute({"query": "RPG open world"}, self.session)
        assert resp.success
        assert len(resp.data["recommendations"]) > 0

    def test_liked_games_excluded_from_results(self):
        resp = self.handler.execute(
            {"query": "RPG", "liked_games": ["Elden Ring"]}, self.session
        )
        names = [g["name"] for g in resp.data["recommendations"]]
        assert "Elden Ring" not in names

    def test_empty_query_asks_for_input(self):
        resp = self.handler.execute({}, self.session)
        assert not resp.success
        assert resp.needs_more_input

    def test_mock_search_returns_list(self):
        results = mock_search("action multiplayer", [], top_k=3)
        assert isinstance(results, list)
        assert len(results) <= 3

    def test_mock_search_excludes_liked(self):
        results = mock_search("RPG", ["Witcher 3"], top_k=5)
        names = [g.get("name", "") for g in results]
        assert not any("Witcher" in n for n in names)

    def test_free_game_recommendation(self):
        resp = self.handler.execute({"query": "free to play battle royale"}, self.session)
        assert resp.success

    def test_response_contains_price_info(self):
        resp = self.handler.execute({"query": "RPG"}, self.session)
        assert "$" in resp.message or "Free" in resp.message
