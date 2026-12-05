"""One shared aiohttp session for every outbound fetch (interact GIFs,
family-tree avatars, profile/rank card avatars).

A fresh ClientSession per call pays a TCP + TLS handshake (and, behind
this host's egress proxy, a CONNECT) every single time. The session is
created lazily on first use inside the running event loop, reused for
the life of the process, and closed by the bot's close().
"""
import aiohttp

_session: aiohttp.ClientSession | None = None


def _get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(trust_env=True)
    return _session


async def fetch_bytes(url: str, timeout: float = 8) -> bytes | None:
    """GET a URL's body, or None on any failure (non-200, network,
    timeout). Never raises."""
    try:
        async with _get_session().get(
                url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status != 200:
                return None
            return await resp.read()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None


async def fetch_json(url: str, timeout: float = 6):
    """GET a URL's JSON payload, or None on any failure. Never raises."""
    try:
        async with _get_session().get(
                url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status != 200:
                return None
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None


async def close() -> None:
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    _session = None
