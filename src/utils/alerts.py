"""Canary/anomaly alerting via the homelab's self-hosted ntfy instance.

Not `ntfy.sh` - reekserver-1 runs its own ntfy (see the ntfy project's
DEPLOYMENT.md), reachable over the same shared Cloudflare Tunnel this app's
dashboard already uses, so this is a plain HTTPS POST rather than anything
requiring Docker network wiring.

Alerting must never crash an ingestion run: a scraper finding its own
anomaly (empty slate, schema drift) is exactly the moment ntfy itself might
also be unreachable, and a raised exception here would mask the original
finding behind an unrelated failure. Every failure path is swallowed after
logging.
"""

from __future__ import annotations

import logging

import httpx

from config.settings import get_settings

logger = logging.getLogger(__name__)


def bounded_message(message: str, limit: int = 3500) -> bytes:
    raw=message.encode('utf-8')
    if len(raw)<=limit:return raw
    suffix=b'\n[Truncated; inspect data-health logs for remaining issues.]'
    return raw[:limit-len(suffix)].decode('utf-8',errors='ignore').encode('utf-8')+suffix


async def notify(message: str, *, title: str | None = None) -> bool:
    """Send to every configured channel (ntfy and/or Discord).

    Returns True if at least one channel accepted the alert.
    """
    settings = get_settings()
    ntfy_ready = bool(settings.ntfy_base_url and settings.ntfy_topic)
    discord_url = settings.discord_webhook_url
    if not ntfy_ready and not discord_url:
        logger.warning("no alert channel configured, dropping alert: %s", message)
        return False

    delivered = False
    async with httpx.AsyncClient(timeout=10.0) as client:
        if ntfy_ready:
            headers = {}
            if settings.ntfy_token:
                headers["Authorization"] = f"Bearer {settings.ntfy_token}"
            if title:
                headers["Title"] = title
            try:
                response = await client.post(
                    f"{settings.ntfy_base_url.rstrip('/')}/{settings.ntfy_topic}",
                    content=bounded_message(message),
                    headers=headers,
                )
                response.raise_for_status()
                delivered = True
            except httpx.HTTPError:
                logger.exception("ntfy alert failed to send")
        if discord_url:
            text = (f"**{title}**\n" if title else "") + message
            payload = {
                # Discord caps content at 2000 characters.
                "content": bounded_message(text, limit=1900).decode("utf-8"),
                "allowed_mentions": {"parse": []},
            }
            try:
                response = await client.post(discord_url, json=payload)
                response.raise_for_status()
                delivered = True
            except httpx.HTTPError as exc:
                # Not logger.exception: httpx error text includes the request
                # URL, and the webhook URL is itself a secret.
                logger.warning("discord alert failed to send: %s", type(exc).__name__)
    return delivered
