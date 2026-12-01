"""Optional lightweight Gemini REST client with Brain / Skeptic model separation.

Uses GEMINI_API_KEY if present in the environment; otherwise returns None so the
pipeline runs deterministically with zero API cost.

Model separation (to avoid shared blind spots):
  - Brain role  : GEMINI_BRAIN_MODEL   (default: gemini-2.5-pro)
  - Skeptic role: GEMINI_SKEPTIC_MODEL (default: gemini-2.5-flash)
"""

import json
import os
import urllib.error
import urllib.request
from typing import Optional

ROLE_DEFAULTS = {
    "brain": ("GEMINI_BRAIN_MODEL", "gemini-2.5-pro"),
    "skeptic": ("GEMINI_SKEPTIC_MODEL", "gemini-2.5-flash"),
    "hands": ("GEMINI_HANDS_MODEL", "gemini-2.5-flash"),
}


def call_gemini(
    prompt: str,
    role: str = "brain",
    model: Optional[str] = None,
    timeout: int = 20,
) -> Optional[str]:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None

    env_var, default_model = ROLE_DEFAULTS.get(role, ("GEMINI_MODEL", "gemini-2.5-flash"))
    model_name = (
        model
        or (os.environ.get(env_var) or "").strip()
        or (os.environ.get("GEMINI_MODEL") or "").strip()
        or default_model
    )
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 600},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts).strip() or None
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        return None
