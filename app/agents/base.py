import asyncio
import logging
import time

log = logging.getLogger("kriza")


class Ctx:
    def __init__(self, cfg, bus, state, llm, sources):
        self.cfg, self.bus, self.state, self.llm, self.sources = cfg, bus, state, llm, sources
        self.agents = {}
        self.imagery = None


def name_of(obj, lang):
    return obj["name"][lang]


class Agent:
    name = ""
    title = {"bg": "", "en": ""}
    role = ""          # LLM system prompt for this agent
    topics: tuple = ()

    def __init__(self, ctx: Ctx):
        self.ctx, self.bus, self.state, self.cfg = ctx, ctx.bus, ctx.state, ctx.cfg
        self.queue: asyncio.Queue = asyncio.Queue()
        self.status, self.handled, self.last, self.error = "idle", 0, 0.0, None
        self.note = {"bg": "", "en": ""}
        for t in self.topics:
            self.bus.subscribe(t, self.queue)

    async def run(self):
        while True:
            msg = await self.queue.get()
            self.status = "busy"
            try:
                await self.handle(msg)
                self.error = None
            except Exception as e:      # an agent must survive a bad message
                self.error = f"{type(e).__name__}: {e}"
                log.exception("agent %s failed on %s", self.name, msg["topic"])
            self.status, self.last = "idle", time.time()
            self.handled += 1

    async def handle(self, msg: dict):
        raise NotImplementedError

    async def say(self, topic: str, payload=None, bg: str = "", en: str = ""):
        self.note = {"bg": bg or topic, "en": en or topic}
        return await self.bus.publish(topic, self.name, payload, self.note)

    async def think(self, prompt: str, lang: str, fallback: str) -> tuple[str, bool]:
        """Ask the local LLM in this agent's role; fall back to the rule-based text."""
        out = await self.ctx.llm.chat(self.role, prompt, lang)
        return (out, True) if out else (fallback, False)

    def info(self) -> dict:
        return {"name": self.name, "title": self.title, "status": self.status, "handled": self.handled,
                "last": self.last, "error": self.error, "note": self.note, "queue": self.queue.qsize()}
