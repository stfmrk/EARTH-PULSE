"""In-process publish/subscribe bus the agents use to talk to each other."""
import asyncio
import time
from collections import defaultdict, deque


class Bus:
    def __init__(self):
        self.subs: dict[str, list[asyncio.Queue]] = defaultdict(list)
        self.log: deque = deque(maxlen=500)
        self.seq = 0

    def subscribe(self, topic: str, queue: asyncio.Queue):
        self.subs[topic].append(queue)

    async def publish(self, topic: str, sender: str, payload=None, note: dict | None = None):
        self.seq += 1
        msg = {"seq": self.seq, "ts": time.time(), "topic": topic, "sender": sender,
               "payload": payload or {}, "note": note or {"bg": topic, "en": topic}}
        self.log.append({k: msg[k] for k in ("seq", "ts", "topic", "sender", "note")})
        for q in self.subs.get(topic, []):
            q.put_nowait(msg)
        return msg
