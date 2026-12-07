"""
WebSocket voice pipeline (low-latency version).

Flow per connection:
  Browser mic (webm/opus) ──WS──▶ Deepgram streaming STT (nova-3, en+hi)
      ▶ end-of-utterance (speech_final / UtteranceEnd)
      ▶ language detect ▶ scope check ▶ streamed LLM
      ▶ per-sentence TTS, synthesised in parallel with the LLM stream
      ▶ audio ──WS──▶ Browser speaker

Latency design:
  * Deepgram connects in parallel with the greeting, so the user is heard at once.
  * A reply starts on Deepgram's end-of-speech signal, not on every "final" segment,
    and the endpointing window is 1 s (STT_ENDPOINTING_MS): long enough for a
    pause between sentences, shorter than Deepgram's old 1.2 s default.
  * TTS for sentence N+1 runs while sentence N is being sent/played.
  * The first chunk is cut early at a comma so the first audio arrives sooner.
  * A cached filler ("Hmm.") is sent only if the real answer is not ready in 0.6 s.
  * A failing TTS provider is skipped for 60 s instead of being retried per sentence.
  * Barge-in: when Deepgram hears the user talk, the current bot turn is cancelled
    and the browser is told to stop playback.

Browser ⇄ server messages (JSON unless noted):
  ▶ server: session, user_partial, user_text, bot_audio, interrupt, turn_end,
            analytics, latency, error
  ◀ client: binary mic audio, {"type":"user_text_input"}, {"type":"interrupt"}
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import random
import re
import time
from typing import Dict, List, Optional

import aiohttp
from fastapi import WebSocket, WebSocketDisconnect

from src.analytics import save_conversation_log
from src.buddies import BUDDIES, fillers, get_buddy, goal_labels
from src.conversation_manager import ConversationManager
from src.language_detector import LanguageDetector
from src.scope_validator import ScopeValidator

logger = logging.getLogger("voice_server")

# Speech-to-text model follows the conversation language. Measured on Indian voices:
#   en-IN → best English and tech terms, names right with keyterms; can't do Hindi.
#   hi    → Hindi + Hinglish (English words stay in Latin script), names right with keyterms.
#   multi → used before: also emits Spanish/French/… words and misheard "Biswajit".
_DG_LANGUAGE = {"en": "en-IN", "hi": "hi", "or": "hi"}
_DG_BASE = (
    "wss://api.deepgram.com/v1/listen?model=nova-3"
    "&punctuate=true&smart_format=true&interim_results=true"
    # ms of silence before Deepgram marks speech_final. 500 ms cut candidates off
    # at the breath between two sentences; 1000 ms lets them pause naturally.
    f"&endpointing={int(os.getenv('STT_ENDPOINTING_MS', '1000'))}"
    f"&utterance_end_ms={int(os.getenv('STT_UTTERANCE_END_MS', '1500'))}"  # backup signal (noisy rooms)
    "&vad_events=true"
    "&encoding=linear16&sample_rate=16000&channels=1"  # raw PCM from the browser worklet
)
# Names/terms Indian candidates commonly say that generic models mishear.
_COMMON_KEYTERMS = ["B.Tech", "M.Tech", "MCA", "BCA", "MBA", "CTC", "LPA", "KIIT", "IIT", "NIT",
                    "Bhubaneswar", "Bengaluru", "Hyderabad", "Pune", "Noida", "Gurugram"]
_DG_KEEPALIVE_INTERVAL = 8      # Deepgram closes after ~10 s without audio
_FILLER_AFTER_S = 0.6           # send a filler if the first real audio isn't ready by then
_BARGE_IN_MIN_WORDS = 2         # interim words needed before we interrupt the bot
_PROVIDER_COOLDOWN_S = 60       # skip a failing TTS provider for this long
_QUOTA_COOLDOWN_S = 900         # …and for 15 min when it says "no credits" / bad key
_MAX_HISTORY = 20               # messages kept besides the system prompt


def _deepgram_url(lang: str, keyterms: List[str]) -> str:
    from urllib.parse import quote
    url = f"{_DG_BASE}&language={_DG_LANGUAGE.get(lang, 'en-IN')}"
    for term in dict.fromkeys(t.strip() for t in keyterms if t and t.strip()):
        url += "&keyterm=" + quote(term)
    return url

_LANG_INSTRUCTION = {
    "en": "Respond in English",
    "hi": "Respond in Hindi, written in Devanagari script",
    "or": "Respond in Odia",
}

_VOICE_RULES = """

## Voice output rules (highest priority)
- Everything you write is spoken aloud by an Indian-accent text-to-speech voice.
- Write plain spoken sentences only: no markdown, bullet points, numbered lists, emojis, code or URLs.
- Keep each reply short: 1 to 3 sentences, under 45 words. Final feedback may use up to 6 sentences.
- Ask at most one question per reply, and put it at the end.
- When responding in Hindi, write in Devanagari script (for example: "आप कैसे हैं?") and keep common English technical words in English.
- The [LANGUAGE INSTRUCTION: …] tag on user messages is for you only: obey it, never write it in your reply.
"""


# ---------------------------------------------------------------------------
# TTS — Sarvam bulbul:v3 (Indian voices) ▶ Edge Indian voices ▶ gTTS (co.in)
# ---------------------------------------------------------------------------

_TTS_CACHE: Dict[tuple, bytes] = {}
_TTS_CACHE_MAX = 600
_provider_down_until: Dict[str, float] = {}
_http: Optional[aiohttp.ClientSession] = None


def _http_session() -> aiohttp.ClientSession:
    global _http
    if _http is None or _http.closed:
        _http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    return _http


def _cache_key(buddy: dict, text: str, lang: str) -> tuple:
    return (buddy["id"], lang, text.strip())


async def _tts(text: str, lang: str, buddy: dict, cache: bool = False) -> Optional[bytes]:
    """Synthesise `text` in the buddy's voice. Returns mp3/wav bytes or None.
    Short phrases are always cached; pass cache=True for long fixed lines (greetings)."""
    key = _cache_key(buddy, text, lang)
    if key in _TTS_CACHE:
        return _TTS_CACHE[key]

    primary = os.getenv("TTS_PROVIDER", "sarvam").lower()
    chain = [p for p in dict.fromkeys([primary, "sarvam", "edge", "gtts"])
             if p != "sarvam" or os.getenv("SARVAM_API_KEY")]
    now = time.monotonic()
    audio = None
    for provider in chain:
        if _provider_down_until.get(provider, 0) > now:
            continue
        t0 = time.perf_counter()
        try:
            audio = await _TTS_PROVIDERS[provider](text, lang, buddy)
            if audio:
                logger.info("TTS %s %.0fms lang=%s chars=%d", provider,
                            (time.perf_counter() - t0) * 1000, lang, len(text))
                break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Out of credits / bad key won't fix itself in a minute.
            quota = any(f"HTTP {c}" in str(exc) for c in (401, 402, 403))
            cooldown = _QUOTA_COOLDOWN_S if quota else _PROVIDER_COOLDOWN_S
            logger.warning("TTS %s failed (%s) — skipping it for %ss", provider, str(exc)[:200], cooldown)
            _provider_down_until[provider] = time.monotonic() + cooldown
    if audio and (cache or len(text) <= 120):
        if len(_TTS_CACHE) >= _TTS_CACHE_MAX:
            _TTS_CACHE.pop(next(iter(_TTS_CACHE)))
        _TTS_CACHE[key] = audio
    return audio


async def _tts_sarvam(text: str, lang: str, buddy: dict) -> bytes:
    lang_code = {"hi": "hi-IN", "or": "od-IN"}.get(lang, "en-IN")
    async with _http_session().post(
        "https://api.sarvam.ai/text-to-speech",
        json={
            "text": text,
            "target_language_code": lang_code,
            "speaker": buddy["sarvam_speaker"],
            "model": "bulbul:v3",
            "pace": float(os.getenv("TTS_PACE", "1.05")),
            "output_audio_codec": "mp3",
        },
        headers={"api-subscription-key": os.getenv("SARVAM_API_KEY", "")},
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}: {(await resp.text())[:200]}")
        data = await resp.json()
        return base64.b64decode(data["audios"][0])


async def _tts_edge(text: str, lang: str, buddy: dict) -> bytes:
    import edge_tts

    voice = buddy["edge"].get(lang, buddy["edge"]["en"])
    communicate = edge_tts.Communicate(text, voice, rate="+8%")
    chunks = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("edge-tts returned empty audio")
    return audio


async def _tts_gtts(text: str, lang: str, buddy: dict) -> bytes:
    import io
    from gtts import gTTS

    def _generate() -> bytes:
        # tld="co.in" → Indian English accent (default "com" is American)
        tts = gTTS(text=text, lang="hi" if lang == "hi" else "en", tld="co.in")
        buf = io.BytesIO()
        tts.write_to_fp(buf)
        return buf.getvalue()

    return await asyncio.get_running_loop().run_in_executor(None, _generate)


async def _tts_elevenlabs(text: str, lang: str, buddy: dict) -> bytes:
    voice_id = (os.getenv("TTS_HI_VOICE_ID") if lang == "hi" else os.getenv("TTS_EN_IN_VOICE_ID")) \
        or "l7kNoIfnJKPg7779LI2t"
    async with _http_session().post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        json={"text": text, "model_id": "eleven_flash_v2_5"},
        headers={"xi-api-key": os.getenv("ELEVEN_API_KEY") or os.getenv("ELEVENLABS_API_KEY", "")},
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return await resp.read()


async def _tts_openai(text: str, lang: str, buddy: dict) -> bytes:
    resp = await _llm_client().audio.speech.create(
        model="gpt-4o-mini-tts",
        voice="shimmer" if buddy["gender"] == "female" else "echo",
        input=text,
        instructions="Speak with a natural Indian English accent, warm and professional.",
    )
    return resp.content


_TTS_PROVIDERS = {
    "sarvam": _tts_sarvam,
    "edge": _tts_edge,
    "gtts": _tts_gtts,
    "elevenlabs": _tts_elevenlabs,
    "openai": _tts_openai,
}


async def prewarm_cache() -> None:
    """Synthesise every buddy's greetings and fillers at startup (parallel, bounded)."""
    sem = asyncio.Semaphore(6)
    jobs = []
    for buddy in BUDDIES.values():
        for lang, greeting in buddy["greeting"].items():
            jobs.append((greeting, lang, buddy))
            jobs.extend((f, lang, buddy) for f in fillers(lang))

    async def one(text, lang, buddy):
        async with sem:
            try:
                await _tts(text, lang, buddy, cache=True)
            except Exception as exc:
                logger.debug("prewarm failed: %s", exc)

    async def warm_llm():
        # Opens the TLS connection to the LLM so the first real turn isn't ~1 s slower.
        try:
            await _llm_client().chat.completions.create(
                model=_llm_model(), messages=[{"role": "user", "content": "Hi"}], max_tokens=1)
        except Exception as exc:
            logger.warning("LLM warm-up failed: %s", exc)

    t0 = time.perf_counter()
    # Load slow-to-import pieces now instead of on the first user turn.
    LanguageDetector().detect("hello, how are you doing today", current_lang="en")
    await asyncio.gather(warm_llm(), *(one(*j) for j in jobs))
    logger.info("TTS cache pre-warmed: %d clips in %.1fs", len(_TTS_CACHE), time.perf_counter() - t0)


# ---------------------------------------------------------------------------
# LLM — streamed, split into speakable chunks
# ---------------------------------------------------------------------------

_llm = None


def _llm_client():
    global _llm
    if _llm is None:
        import openai
        api_key = os.getenv("OPENAI_API_KEY", "")
        base_url = os.getenv("OPENAI_BASE_URL")
        if api_key.startswith("sk-or-v1-") and not base_url:
            base_url = "https://openrouter.ai/api/v1"
        _llm = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
    return _llm


def _llm_model() -> str:
    model = os.getenv("OPENAI_MODEL", "")
    if model:
        return model
    if os.getenv("OPENAI_API_KEY", "").startswith("sk-or-v1-"):
        # Fastest measured on OpenRouter: ~0.6 s to first sentence vs ~0.85 s for gpt-4o-mini.
        return "google/gemini-2.5-flash-lite"
    return "gpt-4o-mini"


# Sentence end = . ! ? । or newline followed by whitespace (so "3.5" or "e.g." mid-stream
# is not split early). The first chunk may also be cut at a comma once it is long enough.
_SENTENCE_END = re.compile(r"[.!?।]+[\"')\]]*\s+|\n+")
_FIRST_CHUNK_COMMA = re.compile(r"[,;:]\s+")
_FIRST_CHUNK_MIN = 45
# Each user message carries a hidden "[LANGUAGE INSTRUCTION: …]" tag. The model
# sometimes copies it into its reply; once that is in the history it repeats it
# every turn, and the voice reads it out. Strip it before anything is spoken.
_ECHOED_TAG = re.compile(r"\[\s*LANGUAGE\s+INSTRUCTION\b[^\]]*\]\s*", re.IGNORECASE)
_TAG_MAX_LEN = 120  # an unclosed "[" longer than this is ordinary text, not the tag


def _strip_echoed_tag(text: str) -> str:
    return _ECHOED_TAG.sub("", text)


def _awaiting_tag_close(buffer: str) -> bool:
    """True while the buffer ends in an unclosed "[…" that may still become the tag."""
    start = buffer.rfind("[")
    return start != -1 and "]" not in buffer[start:] and len(buffer) - start < _TAG_MAX_LEN


async def _stream_llm_sentences(messages: List[dict]):
    stream = await _llm_client().chat.completions.create(
        model=_llm_model(),
        messages=messages,
        temperature=0.6,
        max_tokens=260,
        stream=True,
    )
    buffer = ""
    first = True
    async for chunk in stream:
        if not chunk.choices:
            continue
        buffer = _strip_echoed_tag(buffer + (chunk.choices[0].delta.content or ""))
        while True:
            if _awaiting_tag_close(buffer):
                break  # wait for "]" so a half-received tag is never cut into a sentence
            m = _SENTENCE_END.search(buffer)
            if not m and first and len(buffer) >= _FIRST_CHUNK_MIN:
                commas = list(_FIRST_CHUNK_COMMA.finditer(buffer))
                m = commas[-1] if commas and commas[-1].start() >= 20 else None
            if not m:
                break
            sentence = buffer[:m.end()].strip()
            buffer = buffer[m.end():]
            if sentence:
                first = False
                yield sentence
    tail = _strip_echoed_tag(buffer).strip()
    if tail:
        yield tail


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

class VoiceSession:
    def __init__(self, ws: WebSocket, buddy: dict, start_lang: str, user_name: str = ""):
        self.ws = ws
        self.buddy = buddy
        self.lang = start_lang if start_lang in buddy["greeting"] else "en"
        self.cm = ConversationManager(scenario=buddy["scenario"], goal_rules=buddy.get("goals"))
        self.detector = LanguageDetector()
        self.scope = ScopeValidator(scenario=buddy["scenario"])
        system = self.cm.get_system_prompt() + _VOICE_RULES
        self.user_name = re.sub(r"[^\w .'-]", "", user_name or "", flags=re.UNICODE).strip()[:40]
        if self.user_name:
            system += (f"\n- The person you are talking to is named {self.user_name}. "
                       "Use their name naturally now and then. Speech recognition may write it "
                       "differently (in Devanagari, or as a similar-sounding name); that is still them. "
                       f"Always write the name exactly as \"{self.user_name}\" in Latin letters, "
                       "even inside a Hindi reply.")
        self.messages: List[dict] = [{"role": "system", "content": system}]
        # Words the speech recogniser should favour: the user's name first, then the
        # buddy's domain terms (tech stacks etc.), then common Indian education/place terms.
        self.keyterms = ([self.user_name] + self.user_name.split() if self.user_name else []) \
            + buddy.get("keyterms", []) + _COMMON_KEYTERMS
        self.dg_ws = None
        self.stt_lang: Optional[str] = None
        self.send_lock = asyncio.Lock()
        self.closed = False
        self.pending: List[str] = []          # final STT segments of the current utterance
        self.turn_id = 0
        self.task: Optional[asyncio.Task] = None
        self.turn_text = ""
        self.turn_spoke = False               # has the current turn sent any audio yet?
        self.interrupted_turn = -1

    # ── sending ─────────────────────────────────────────────────────────
    async def send(self, payload: dict) -> None:
        if self.closed:
            return
        async with self.send_lock:
            try:
                await self.ws.send_json(payload)
            except Exception:
                self.closed = True

    async def send_audio(self, turn: int, text: Optional[str], audio: Optional[bytes], lang: str) -> None:
        await self.send({
            "type": "bot_audio",
            "turn": turn,
            "text": text,
            "lang": lang,
            "audio": base64.b64encode(audio).decode() if audio else None,
        })

    async def send_analytics(self) -> None:
        await self.send({
            "type": "analytics",
            "sentiment": self.cm.sentiment,
            "lang": self.lang,
            "turn_count": self.cm.turn_count,
            "scope_violations": len(self.cm.scope_violations),
            "goals": self.cm.get_screening_goals(),
        })

    # ── lifecycle ───────────────────────────────────────────────────────
    async def run(self) -> None:
        b = self.buddy
        await self.send({
            "type": "session",
            "buddy": {"id": b["id"], "name": b["name"], "short_name": b["short_name"],
                      "role": b["role"], "color": b["color"]},
            "goals": goal_labels(b),
            "lang": self.lang,
        })

        dg_key = os.getenv("DEEPGRAM_API_KEY", "")
        if not dg_key:
            await self.send({"type": "error", "text": "DEEPGRAM_API_KEY is not configured on the server."})
            return

        # Mic audio is buffered here, so nothing is lost while Deepgram (re)connects.
        self.audio_q: asyncio.Queue = asyncio.Queue(maxsize=400)   # ~20 s of 50 ms frames
        # Greeting runs in parallel with the Deepgram connection → no deaf period.
        self.task = asyncio.create_task(self._greet())
        client = asyncio.create_task(self._read_client())
        stt = asyncio.create_task(self._deepgram_loop(dg_key))
        try:
            done, _ = await asyncio.wait({client, stt}, return_when=asyncio.FIRST_COMPLETED)
            for w in done:
                if not w.cancelled() and w.exception():
                    logger.error("Session worker failed", exc_info=w.exception())
        finally:
            self.closed = True
            client.cancel()
            stt.cancel()
            if self.task and not self.task.done():
                self.task.cancel()
            try:
                save_conversation_log(self.cm.to_context_dict(), log_dir=os.getenv("LOG_DIR", "logs"))
            except Exception as exc:
                logger.error("Failed to save log: %s", exc)

    async def _deepgram_loop(self, dg_key: str) -> None:
        """Keep a Deepgram stream open for the whole call, reconnecting if it drops."""
        failures = 0
        first = True
        async with aiohttp.ClientSession() as http:
            while not self.closed:
                stt_lang = self.lang
                try:
                    async with http.ws_connect(
                        _deepgram_url(stt_lang, self.keyterms),
                        headers={"Authorization": f"Token {dg_key}"},
                        heartbeat=30,
                        timeout=aiohttp.ClientTimeout(total=None, connect=10),
                    ) as dg_ws:
                        self.dg_ws, self.stt_lang = dg_ws, stt_lang
                        logger.info("Deepgram %s — buddy=%s model-language=%s",
                                    "connected" if first else "reconnected", self.buddy["id"],
                                    _DG_LANGUAGE.get(stt_lang))
                        if first:
                            await self.send({"type": "listening"})
                        first, failures = False, 0
                        if self.stt_lang != self.lang:      # language changed while connecting
                            self._sync_stt_language()
                        workers = [asyncio.create_task(self._pump_audio(dg_ws)),
                                   asyncio.create_task(self._read_deepgram(dg_ws)),
                                   asyncio.create_task(self._keepalive(dg_ws))]
                        try:
                            await asyncio.wait(workers[:2], return_when=asyncio.FIRST_COMPLETED)
                        finally:
                            for w in workers:
                                w.cancel()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failures += 1
                    logger.error("Deepgram connection error (%d): %s", failures, exc)
                    if failures >= 3:
                        await self.send({"type": "error",
                                         "text": "Speech recognition is unavailable. Check DEEPGRAM_API_KEY."})
                        return
                    await asyncio.sleep(0.5 * failures)
                if self.pending:          # don't lose words said just before a drop
                    self._flush()

    def _sync_stt_language(self) -> None:
        """Switch the speech model when the conversation language changes
        (closing the stream makes _deepgram_loop reconnect with the new language;
        mic audio keeps queueing meanwhile, so nothing is lost)."""
        if self.dg_ws is None or self.dg_ws.closed or self.stt_lang is None:
            return
        if _DG_LANGUAGE.get(self.lang) != _DG_LANGUAGE.get(self.stt_lang):
            logger.info("Switching speech model %s → %s",
                        _DG_LANGUAGE.get(self.stt_lang), _DG_LANGUAGE.get(self.lang))
            asyncio.create_task(self.dg_ws.close())

    async def set_language(self, lang: str) -> None:
        if lang not in ("en", "hi") or lang == self.lang:
            return
        self.lang = lang
        self._sync_stt_language()
        await self.send_analytics()

    async def _pump_audio(self, dg_ws) -> None:
        while True:
            chunk = await self.audio_q.get()
            await dg_ws.send_bytes(chunk)

    async def _greet(self) -> None:
        text = self.buddy["greeting"][self.lang]
        self.cm.add_turn("assistant", text, language=self.lang)
        self.messages.append({"role": "assistant", "content": text})
        audio = await _tts(text, self.lang, self.buddy, cache=True)
        await self.send_audio(0, text, audio, self.lang)
        await self.send({"type": "turn_end", "turn": 0})

    # ── inbound: browser ────────────────────────────────────────────────
    async def _read_client(self) -> None:
        try:
            while True:
                msg = await self.ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    chunk = msg["bytes"]
                    if chunk == b"\x09\x09\x09\x09":     # legacy interrupt signal
                        self._cancel_turn()
                        continue
                    if self.audio_q.full():               # Deepgram down for a long time
                        self.audio_q.get_nowait()
                    self.audio_q.put_nowait(chunk)
                elif msg.get("text"):
                    try:
                        data = json.loads(msg["text"])
                    except ValueError:
                        continue
                    if data.get("type") == "user_text_input" and data.get("text", "").strip():
                        self.start_turn(data["text"].strip())
                    elif data.get("type") == "interrupt":
                        self._cancel_turn()
                    elif data.get("type") == "set_lang":
                        await self.set_language(data.get("lang", ""))
        except (WebSocketDisconnect, RuntimeError):
            return

    async def _keepalive(self, dg_ws) -> None:
        while not dg_ws.closed:
            await asyncio.sleep(_DG_KEEPALIVE_INTERVAL)
            try:
                await dg_ws.send_str(json.dumps({"type": "KeepAlive"}))
            except Exception:
                return

    # ── inbound: Deepgram ───────────────────────────────────────────────
    async def _read_deepgram(self, dg_ws) -> None:
        async for msg in dg_ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            kind = data.get("type")
            if kind == "Results":
                alts = data.get("channel", {}).get("alternatives") or [{}]
                transcript = (alts[0].get("transcript") or "").strip()
                if data.get("is_final"):
                    if transcript:
                        self.pending.append(transcript)
                    if data.get("speech_final") and self.pending:
                        self._flush()
                    elif transcript:
                        await self.send({"type": "user_partial", "text": " ".join(self.pending)})
                elif transcript:
                    await self.send({"type": "user_partial", "text": " ".join(self.pending + [transcript])})
                    if len(transcript.split()) >= _BARGE_IN_MIN_WORDS:
                        await self._barge_in()
            elif kind == "UtteranceEnd":
                if self.pending:
                    self._flush()
            elif kind == "Error":
                logger.error("Deepgram error: %s", data)
                await self.send({"type": "error", "text": "Speech recognition error. Please try again."})

    def _flush(self) -> None:
        text = " ".join(self.pending).strip()
        self.pending.clear()
        if text:
            self.start_turn(text)

    async def _barge_in(self) -> None:
        """User started talking: stop the bot (once per turn)."""
        if self.interrupted_turn == self.turn_id:
            return
        self.interrupted_turn = self.turn_id
        if self.task and not self.task.done() and self.turn_spoke:
            self.task.cancel()
        await self.send({"type": "interrupt", "turn": self.turn_id})

    def _cancel_turn(self) -> None:
        self.interrupted_turn = self.turn_id
        if self.task and not self.task.done():
            self.task.cancel()

    # ── turns ───────────────────────────────────────────────────────────
    def start_turn(self, text: str) -> None:
        prev = self.task
        if prev and not prev.done():
            # The user kept talking before the bot said anything → treat as one utterance.
            if not self.turn_spoke and self.turn_id > 0:
                text = f"{self.turn_text} {text}"
            prev.cancel()
        self.turn_id += 1
        self.turn_text = text
        self.turn_spoke = False
        self.task = asyncio.create_task(self._run_turn(text, self.turn_id))

    async def _run_turn(self, text: str, turn: int) -> None:
        t0 = time.perf_counter()
        lang = self.detector.detect(text, current_lang=self.lang)
        if lang != self.lang:
            logger.info("Language → %s", lang)
        self.lang = lang
        self._sync_stt_language()
        logger.info("User [%s] t%d: %s", lang, turn, text)

        in_scope, topic = self.scope.check(text)
        self.cm.add_turn("user", text, language=lang, topic=topic or "general")
        user_hist_entry = self.cm.conversation_history[-1]
        await self.send({"type": "user_text", "turn": turn, "text": text, "lang": lang})

        if not in_scope:
            self.cm.record_scope_violation(topic or "unknown")
            reply = self.scope.get_out_of_scope_reply(lang, topic)
            audio = await _tts(reply, lang, self.buddy)
            self.turn_spoke = True
            await self.send_audio(turn, reply, audio, lang)
            self.cm.add_turn("assistant", reply, language=lang)
            self.messages += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
            await self.send_analytics()
            await self.send({"type": "turn_end", "turn": turn})
            return

        user_msg = {"role": "user", "content": f"{text}\n\n[LANGUAGE INSTRUCTION: {_LANG_INSTRUCTION[lang]}]"}
        self.messages.append(user_msg)
        await self.send_analytics()

        queue: asyncio.Queue = asyncio.Queue()
        tts_tasks: List[asyncio.Task] = []
        spoken: List[str] = []
        timing = {"llm_first_ms": None}
        # One synthesis at a time, in order: parallel requests slow each other down
        # (measured on Edge: first sentence 2.3 s with 4 in flight vs ~0.9 s alone).
        # Sentence N+1 is still synthesised while sentence N is playing.
        tts_gate = asyncio.Lock()

        async def tts_in_order(sentence: str):
            async with tts_gate:
                return await _tts(sentence, lang, self.buddy)

        async def produce():
            try:
                async for sentence in _stream_llm_sentences(self.messages):
                    if timing["llm_first_ms"] is None:
                        timing["llm_first_ms"] = round((time.perf_counter() - t0) * 1000)
                    t = asyncio.create_task(tts_in_order(sentence))
                    tts_tasks.append(t)
                    await queue.put((sentence, t))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("LLM stream error: %s", exc)
                msg = ("माफ़ कीजिए, एक तकनीकी दिक्कत आ गई। क्या आप दोबारा बोल सकते हैं?" if lang == "hi"
                       else "Sorry, I had a small technical issue. Could you please say that again?")
                await queue.put((msg, asyncio.create_task(_tts(msg, lang, self.buddy))))
            finally:
                await queue.put(None)

        async def next_ready():
            item = await queue.get()
            if item is None:
                return None
            sentence, t = item
            return sentence, await t

        producer = asyncio.create_task(produce())
        pending_next: Optional[asyncio.Future] = None
        completed = False
        try:
            first = True
            while True:
                pending_next = asyncio.ensure_future(next_ready())
                if first:
                    done, _ = await asyncio.wait({pending_next}, timeout=_FILLER_AFTER_S)
                    if not done:
                        await self._send_filler(turn, lang)
                result = await pending_next
                pending_next = None
                if result is None:
                    break
                sentence, audio = result
                if first:
                    first = False
                    total = round((time.perf_counter() - t0) * 1000)
                    logger.info("Latency t%d: llm_first=%sms first_audio=%sms",
                                turn, timing["llm_first_ms"], total)
                    await self.send({"type": "latency", "turn": turn, "llm_ms": timing["llm_first_ms"],
                                     "total_ms": total})
                self.turn_spoke = True
                spoken.append(sentence)
                await self.send_audio(turn, sentence, audio, lang)
            completed = True
        finally:
            producer.cancel()
            if pending_next:
                pending_next.cancel()
            for t in tts_tasks:
                t.cancel()
            if spoken:
                reply = " ".join(spoken)
                if not completed:
                    reply += " —"     # tells the LLM it was cut off by the user
                self.messages.append({"role": "assistant", "content": reply})
                self.cm.add_turn("assistant", reply, language=lang)
                logger.info("Bot [%s] t%d: %s", lang, turn, reply)
            else:
                # Nothing was said: drop this user turn so a follow-up can be merged with it.
                if user_msg in self.messages:
                    self.messages.remove(user_msg)
                if not completed and self.cm.conversation_history and \
                        self.cm.conversation_history[-1] is user_hist_entry:
                    self.cm.conversation_history.pop()
                    self.cm.turn_count -= 1
            if len(self.messages) > _MAX_HISTORY + 1:
                self.messages[1:] = self.messages[-_MAX_HISTORY:]

        await self.send_analytics()
        await self.send({"type": "turn_end", "turn": turn})

    async def _send_filler(self, turn: int, lang: str) -> None:
        cached = [f for f in fillers(lang) if _cache_key(self.buddy, f, lang) in _TTS_CACHE]
        if cached:
            text = random.choice(cached)
            await self.send_audio(turn, None, _TTS_CACHE[_cache_key(self.buddy, text, lang)], lang)


async def handle_voice_session(ws: WebSocket, buddy_id: str, lang: str = "en", name: str = "") -> None:
    await VoiceSession(ws, get_buddy(buddy_id), lang, user_name=name).run()
