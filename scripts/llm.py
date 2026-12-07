"""One call to the optional AI endpoint (standard library only).

Reads the same secrets as the news collector and the blog writer:
SUMMARY_ENDPOINT, SUMMARY_API_KEY, SUMMARY_MODEL. Without all three, chat()
returns None and callers fall back to their templates.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None   # never resend the key to another host


def configured() -> bool:
    return all(os.environ.get(k, "").strip()
               for k in ("SUMMARY_ENDPOINT", "SUMMARY_API_KEY", "SUMMARY_MODEL"))


def chat(system: str, user: str, max_tokens: int = 1500, temperature: float = 0.3,
         timeout: int = 120) -> str | None:
    if not configured():
        return None
    endpoint = os.environ["SUMMARY_ENDPOINT"].strip()
    token = os.environ["SUMMARY_API_KEY"].strip()
    body = json.dumps({
        "model": os.environ["SUMMARY_MODEL"].strip(), "temperature": temperature, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "api-key": token,
        "Content-Type": "application/json", "User-Agent": "copilot-agent-watch"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
            return json.loads(resp.read())["choices"][0]["message"]["content"] or ""
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        print(f"  model call failed ({exc})", file=sys.stderr)
        return None


def parse_json(reply: str):
    """The first JSON object or array in a model reply, or None."""
    pairs = sorted(((reply.find(o), o, c) for o, c in (("{", "}"), ("[", "]")) if o in reply))
    for start, _, close_c in pairs:           # whichever opens first wraps the other
        end = reply.rfind(close_c)
        if 0 <= start < end:
            try:
                return json.loads(reply[start:end + 1])
            except json.JSONDecodeError:
                continue
    return None
