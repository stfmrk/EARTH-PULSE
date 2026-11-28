"""Local LLM access through Ollama. Every caller must supply a rule-based fallback."""
import asyncio
import time

import httpx

LANG = {"bg": "Отговаряй само на български език.", "en": "Answer in English only."}


class LLM:
    def __init__(self, cfg: dict):
        self.cfg = cfg["ollama"]
        self.lock = asyncio.Semaphore(1)   # one local generation at a time
        self.available = False
        self.checked = 0.0
        self.detail = "not checked"
        self.calls = 0

    async def check(self, force=False) -> bool:
        if not self.cfg["enabled"]:
            self.available, self.detail = False, "disabled in config"
            return False
        if not force and time.time() - self.checked < 60:
            return self.available
        self.checked = time.time()
        try:
            async with httpx.AsyncClient(timeout=4, trust_env=False) as c:
                r = await c.get(self.cfg["url"].rstrip("/") + "/api/tags")
                r.raise_for_status()
                names = [m.get("name", "") for m in r.json().get("models", [])]
            want = self.cfg["model"]
            self.available = any(n == want or n.split(":")[0] == want.split(":")[0] for n in names)
            self.detail = "ok" if self.available else f"model {want} not pulled (have: {', '.join(names) or 'none'})"
        except Exception as e:
            self.available, self.detail = False, f"unreachable: {type(e).__name__}"
        return self.available

    async def chat(self, system: str, user: str, lang: str = "bg") -> str | None:
        if not await self.check():
            return None
        body = {"model": self.cfg["model"], "stream": False, "options": {"temperature": 0.2},
                "messages": [{"role": "system", "content": system + " " + LANG.get(lang, LANG["en"])},
                             {"role": "user", "content": user}]}
        try:
            async with self.lock:
                async with httpx.AsyncClient(timeout=self.cfg["timeout"], trust_env=False) as c:
                    r = await c.post(self.cfg["url"].rstrip("/") + "/api/chat", json=body)
                    r.raise_for_status()
                    self.calls += 1
                    return (r.json().get("message", {}).get("content") or "").strip() or None
        except Exception as e:
            self.detail = f"error: {type(e).__name__}"
            self.checked = 0
            return None

    def status(self) -> dict:
        return {"enabled": self.cfg["enabled"], "available": self.available, "model": self.cfg["model"],
                "detail": self.detail, "calls": self.calls}
