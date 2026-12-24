"""Web addresses without tracking, so the same job always has the same address."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Exact names only. An unknown parameter is kept, because it could be the job's ID.
_TRACKING = {
    *("fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid", "igshid"),
    *("mc_cid", "mc_eid", "_ga", "_gl", "_hsenc", "_hsmi", "mkt_tok", "ref", "refid", "ref_src"),
    *("referrer", "trk", "trackingid", "trkinfo", "gh_src", "lever-source", "lever-origin"),
    *("src", "source", "campaign", "cmpid", "originalsubdomain", "sessionid", "jsessionid"),
}
_BOARD_NOISE = {"tk", "from", "advn", "adid", "xkcb", "position", "pagenum", "sjdu", "acatk", "pub"}
BOARD_HOSTS = (
    *("linkedin", "indeed", "bayt", "naukri", "naukrigulf", "gulftalent", "glassdoor"),
    *("ziprecruiter", "seek", "hellowork", "bdjobs", "monster", "monstergulf", "jooble"),
)


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def is_job_board(url: str) -> bool:
    return any(part in BOARD_HOSTS for part in _host(url).split("."))


def clean_url(url: str) -> str:
    """Remove tracking and keep everything that could identify the job."""
    parts = urlsplit(url.strip())
    noise = _TRACKING | (_BOARD_NOISE if is_job_board(url) else set())
    kept = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if name.lower() not in noise and not name.lower().startswith("utm_")
    ]
    host = (parts.hostname or "").lower()
    default = {"http": 80, "https": 443}.get(parts.scheme.lower())
    try:
        port = f":{parts.port}" if parts.port and parts.port != default else ""
    except ValueError:
        port = ""
    # Some career sites put the job in the fragment, such as "#/jobs/12". Others only scroll.
    fragment = parts.fragment if re.search(r"/|=|!", parts.fragment) else ""
    path = re.sub(r";jsessionid=[^/?#]*", "", parts.path, flags=re.IGNORECASE) or "/"
    return urlunsplit((parts.scheme.lower(), host + port, path, urlencode(kept), fragment))


def url_key(url: str) -> str:
    """For comparing only: ignores http or https, "www", a last slash and parameter order."""
    parts = urlsplit(clean_url(url))
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return f"{_host(url)}{parts.path.rstrip('/')}?{query}#{parts.fragment}"
