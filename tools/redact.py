"""Mask tenant URL/host, API key and licence in text that leaves the runner's masked log
(issue bodies, artifacts, saved responses). GitHub masks secrets in logs only."""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse


def redact(text: str) -> str:
    """Error text can carry the tenant URL, host, API key or licence (e.g. a requests
    ConnectionError). GitHub masks secrets in logs only, not in issues or artifacts."""
    text = str(text)
    url = os.environ.get("MAXIMO_BASE_URL", "")
    secrets = [(url.rstrip("/"), "<MAXIMO_BASE_URL>"), (urlparse(url).hostname or "", "<MAXIMO_HOST>"),
               (os.environ.get("MAXIMO_API_KEY", ""), "***"), (os.environ.get("MAXDEV_LICENSE", ""), "***")]
    for value, mask in sorted(secrets, key=lambda x: -len(x[0])):
        if len(value) >= 4:
            text = text.replace(value, mask)
    return re.sub(r"(?i)(apikey|api_key|password|token|_lid|lid)=[^&\s'\"]+", r"\1=***", text)
