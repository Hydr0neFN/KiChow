"""Adapters for the optional second look: send one picture and a few yes/no questions to a decision model.

An adapter answers {question id: probability of "yes"} plus the name of whatever really answered. It never
invents an answer: no key, no network, a server without vision or a malformed reply raises LookError, and the
caller reports that picture as NOT checked.

Names of services live in this file only. Standard library only.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException

DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
DECISIONS_MODEL = "gemini-decision-2"
TIMEOUT = 90
RETRY_WAITS = (4, 12)            # seconds before the 2nd and 3rd try, on 429 / 5xx / a network error


class LookError(Exception):
    """This picture was not checked. `fatal`: the next picture would fail the same way."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):         # a redirect would carry the key and the drawing to another host
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _post(url: str, headers: dict, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    for wait in (*RETRY_WAITS, None):
        try:
            with _opener.open(req, timeout=TIMEOUT) as r:
                d = json.loads(r.read().decode("utf-8"))
            if not isinstance(d, dict):
                raise LookError("the reply is not a JSON object")
            return d
        except urllib.error.HTTPError as e:
            try:
                text = " ".join(e.read(400).decode("utf-8", "replace").split())[:200]
            except OSError:
                text = ""
            again = e.code == 429 or e.code >= 500
            if not again or wait is None or "no vision" in text.lower():
                raise LookError(f"HTTP {e.code} {text}".strip(), fatal=not again or "no vision" in text.lower()) from None
        except (OSError, ValueError, HTTPException) as e:   # URLError, timeouts = OSError; not JSON = ValueError; cut = the last
            if wait is None:
                raise LookError(f"{type(e).__name__}: {e}"[:200], fatal=isinstance(e, OSError)) from None
        time.sleep(wait)
    raise LookError("no answer")


def _p(v) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise LookError("the reply holds no probability") from None
    if not 0.0 <= v <= 1.0:
        raise LookError(f"probability out of range: {v}")
    return v


class Decisions:
    """The hosted Decisions API: all questions about one picture in one call."""
    parallel = 3
    needs_key = True

    def __init__(self, url, model, key):
        self.url, self.model, self.key = url or DECISIONS_URL, model or DECISIONS_MODEL, key

    def ask(self, png: bytes, questions: dict) -> tuple[dict, str]:
        r = _post(self.url, {"x-goog-api-key": self.key}, {
            "model": self.model,
            "input": [{"type": "text", "text": "KiCad schematic drawing."},
                      {"type": "image", "mime_type": "image/png", "data": base64.b64encode(png).decode(), "resolution": "high"}],
            "questions": {k: {"type": "noul", "instructions": q, "criteria": {"true_description": y, "false_description": n}}
                          for k, (q, y, n) in questions.items()}})
        a = r.get("answers")
        if not isinstance(a, dict):
            raise LookError("the reply holds no answers")
        return {k: _p((a.get(k) or {}).get("noul")) for k in questions}, str(r.get("model") or self.model)


class Options:
    """A self-hosted decision server: POST <url>/v1/decision {question, options, images} -> {probs, backend}."""
    parallel = 1
    needs_key = False

    def __init__(self, url, model, key):
        self.url, self.model, self.key = url.rstrip("/") + "/v1/decision", model, key

    def ask(self, png: bytes, questions: dict) -> tuple[dict, str]:
        img = [{"mime_type": "image/png", "data": base64.b64encode(png).decode()}]
        out, who = {}, set()
        for k, (q, y, n) in questions.items():
            r = _post(self.url, {"Authorization": "Bearer " + self.key} if self.key else {},
                      {"question": q, "options": ["yes: " + y, "no: " + n], "images": img, "private": True,
                       **({"model": self.model} if self.model else {})})
            probs = r.get("probs") if isinstance(r.get("probs"), dict) else {}
            out[k] = _p(next((v for o, v in probs.items() if str(o).startswith("yes")), None))
            who.add(str(r.get("backend") or "unnamed backend"))
        return out, " + ".join(sorted(who))


PROVIDERS = {"decisions": Decisions, "options": Options}


def validate(settings: dict) -> dict | None:
    """Offline check of `second_look` settings: ``{'message', 'fix', 'scope'}`` when invalid, else None."""
    name = settings.get("provider")
    if name not in PROVIDERS:
        return {"message": f"second_look.provider must be one of {sorted(PROVIDERS)} (got {name!r})",
                "fix": "Use decisions, options, or null", "scope": "second_look"}
    cls, url, env = PROVIDERS[name], settings.get("url"), settings.get("key_env")
    if cls is Options and not url:
        return {"message": "second_look.url is missing: the address of the decision server, e.g. http://192.168.1.20:8097",
                "fix": "Set second_look.url for options, or turn it off.", "scope": "second_look"}
    if url:
        u = urllib.parse.urlsplit(url)
        if u.scheme not in (("https",) if cls.needs_key else ("http", "https")) or not u.hostname:
            return {"message": f"second_look.url must be an {'https' if cls.needs_key else 'http or https'} address",
                    "fix": "Set second_look.url to a valid address, or turn it off.", "scope": "second_look"}
    if cls.needs_key and not env:
        return {"message": "second_look.key_env is missing: the NAME of the environment variable that holds the API key",
                "fix": "Set second_look.key_env to the environment variable name, or turn it off.", "scope": "second_look"}
    return None


def make(settings: dict):
    """The adapter for the `second_look` settings. ValueError says what is missing."""
    bad = validate(settings)
    if bad:
        raise ValueError(bad["message"])
    cls, url, env = PROVIDERS[settings["provider"]], settings.get("url"), settings.get("key_env")
    key = (os.environ.get(env) or "").strip() if env else ""
    if env and not key:
        raise ValueError(f"the environment variable {env} (second_look.key_env) is empty or not set for the KiChow server")
    return cls(url, settings.get("model"), key)
