"""Guards the App config that run_adk.py builds at boot.

A malformed config here is a crash on startup, not a degraded feature —
these run without a model, a key, or a network call.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.harness import AgentHarness  # noqa: E402


class TestCompactionConfig:
    def test_builds_without_raising(self):
        """ADK validates trigger pairs in a model_validator: an incomplete
        pair raises at construction and takes the whole server down."""
        AgentHarness.get("test-app").compaction_config

    def test_sets_the_token_threshold_pair_together(self):
        cfg = AgentHarness.get("test-app").compaction_config

        assert (cfg.token_threshold is None) == (cfg.event_retention_size is None)

    def test_sets_the_sliding_window_pair_together(self):
        cfg = AgentHarness.get("test-app").compaction_config

        assert (cfg.compaction_interval is None) == (cfg.overlap_size is None)


class TestSessionStoreSharing:
    """A cron run must be able to see a conversation the UI created.

    In DEV_MODE the ADK app and our own runner each build a private
    InMemorySessionService, so a scheduled follow-up wakes up with no
    history. Pointing SESSION_SERVICE_URI at one store (e.g. sqlite) has to
    be honored on BOTH sides, and must not carry Postgres-only connect args.
    """

    @pytest.fixture(autouse=True)
    def _fresh_harness(self):
        AgentHarness.reset()
        yield
        AgentHarness.reset()

    def test_dev_mode_still_defaults_to_in_memory(self, monkeypatch):
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.delenv("SESSION_SERVICE_URI", raising=False)
        assert AgentHarness.get("t").session_service_uri is None

    def test_dev_mode_honors_an_explicit_session_uri(self, monkeypatch, tmp_path):
        uri = f"sqlite+aiosqlite:///{tmp_path}/sessions.db"
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("SESSION_SERVICE_URI", uri)
        harness = AgentHarness.get("t")
        assert harness.session_service_uri == uri
        assert type(harness.session_service).__name__ == "DatabaseSessionService"

    def test_sqlite_gets_no_postgres_ssl_args(self, monkeypatch, tmp_path):
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("SESSION_SERVICE_URI", f"sqlite+aiosqlite:///{tmp_path}/s.db")
        assert AgentHarness.get("t").session_db_kwargs == {}

    def test_postgres_keeps_ssl_args(self, monkeypatch):
        monkeypatch.setenv("DEV_MODE", "false")
        monkeypatch.setenv("SESSION_SERVICE_URI", "postgresql://u:p@h/db")
        assert AgentHarness.get("t").session_db_kwargs == {
            "connect_args": {"ssl": "require"}
        }

    def test_relative_sqlite_uri_survives_normalization(self, monkeypatch):
        """The value .env.example ships must reach SQLAlchemy intact.

        urlunsplit() drops an empty authority, so a naive round-trip turns
        ``sqlite+aiosqlite:///./x.db`` into ``sqlite+aiosqlite:/./x.db`` and
        DatabaseSessionService raises at boot. An absolute path hides this
        (its own leading ``//`` re-supplies the marker), which is why every
        tmp_path-based test above passes.
        """
        uri = "sqlite+aiosqlite:///./.adk/sessions.db"
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("SESSION_SERVICE_URI", uri)

        assert AgentHarness.get("t").session_service_uri == uri

    def test_relative_sqlite_uri_is_parseable_by_sqlalchemy(self, monkeypatch):
        """The real failure was downstream of us — assert the contract."""
        from sqlalchemy.engine.url import make_url

        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("SESSION_SERVICE_URI", "sqlite+aiosqlite:///./.adk/sessions.db")

        make_url(AgentHarness.get("t").session_service_uri)
