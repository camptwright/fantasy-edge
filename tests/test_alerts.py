"""ntfy alerting: no-ops when unconfigured, never raises on delivery failure."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from src.utils.alerts import notify

UNCONFIGURED = SimpleNamespace(
    ntfy_base_url="", ntfy_topic="", ntfy_token="", discord_webhook_url=""
)
CONFIGURED = SimpleNamespace(
    ntfy_base_url="https://ntfy.example.com",
    ntfy_topic="fantasy-edge-alerts",
    ntfy_token="secret-token",
    discord_webhook_url="",
)


async def test_notify_is_a_noop_when_ntfy_is_not_configured():
    with patch("src.utils.alerts.httpx.AsyncClient") as mock_client:
        with patch("src.utils.alerts.get_settings", return_value=UNCONFIGURED):
            await notify("DK scraper returned 0 rows")
    mock_client.assert_not_called()


async def test_notify_posts_to_the_configured_topic_with_auth():
    mock_session = AsyncMock()
    mock_session.post = AsyncMock(
        return_value=httpx.Response(200, request=httpx.Request("POST", "https://x"))
    )
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("src.utils.alerts.get_settings", return_value=CONFIGURED),
        patch("src.utils.alerts.httpx.AsyncClient", return_value=mock_session),
    ):
        await notify("DK scraper returned 0 rows", title="Scraper anomaly")

    mock_session.post.assert_awaited_once()
    url, kwargs = mock_session.post.call_args.args, mock_session.post.call_args.kwargs
    assert url[0] == "https://ntfy.example.com/fantasy-edge-alerts"
    assert kwargs["headers"]["Authorization"] == "Bearer secret-token"
    assert kwargs["headers"]["Title"] == "Scraper anomaly"


async def test_notify_swallows_delivery_failures():
    mock_session = AsyncMock()
    mock_session.post = AsyncMock(side_effect=httpx.ConnectError("refused"))
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("src.utils.alerts.get_settings", return_value=CONFIGURED),
        patch("src.utils.alerts.httpx.AsyncClient", return_value=mock_session),
    ):
        await notify("this must not raise even though ntfy is unreachable")


DISCORD_ONLY = SimpleNamespace(
    ntfy_base_url="",
    ntfy_topic="",
    ntfy_token="",
    discord_webhook_url="https://discord.example.com/api/webhooks/1/secret",
)


def _session(post):
    session = AsyncMock()
    session.post = post
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    return session


async def test_notify_posts_to_discord_without_mentions():
    ok = httpx.Response(204, request=httpx.Request("POST", "https://x"))
    session = _session(AsyncMock(return_value=ok))
    with (
        patch("src.utils.alerts.get_settings", return_value=DISCORD_ONLY),
        patch("src.utils.alerts.httpx.AsyncClient", return_value=session),
    ):
        assert await notify("x" * 5000, title="Scraper anomaly") is True

    url = session.post.call_args.args[0]
    payload = session.post.call_args.kwargs["json"]
    assert url == DISCORD_ONLY.discord_webhook_url
    assert payload["content"].startswith("**Scraper anomaly**\n")
    assert len(payload["content"]) <= 2000
    assert payload["allowed_mentions"] == {"parse": []}


async def test_discord_failure_never_logs_the_webhook_url(caplog):
    session = _session(AsyncMock(side_effect=httpx.ConnectError(
        "refused https://discord.example.com/api/webhooks/1/secret")))
    with (
        patch("src.utils.alerts.get_settings", return_value=DISCORD_ONLY),
        patch("src.utils.alerts.httpx.AsyncClient", return_value=session),
    ):
        assert await notify("boom") is False
    assert "secret" not in caplog.text
