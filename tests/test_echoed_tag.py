"""The hidden [LANGUAGE INSTRUCTION: …] tag must never reach the voice, even when
the LLM copies it into its reply and the stream splits it across chunks."""
import asyncio
from types import SimpleNamespace

from src import voice_server as vs


def _fake_client(pieces):
    async def stream():
        for p in pieces:
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=p))])

    async def create(**_):
        return stream()

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def _sentences(monkeypatch, pieces):
    monkeypatch.setattr(vs, "_llm_client", lambda: _fake_client(pieces))
    monkeypatch.setattr(vs, "_llm_model", lambda: "test")

    async def run():
        return [s async for s in vs._stream_llm_sentences([])]

    return asyncio.run(run())


def test_tag_split_across_chunks_is_removed(monkeypatch):
    out = _sentences(monkeypatch, [
        "[LANGUAGE INSTR", "UCTION: Respond in Hindi, written in ", "Devanagari script] ",
        "बिल्कुल, Rahul. ", "हम हिंदी में बात कर सकते हैं। ", "आपकी सबसे बड़ी ताकत क्या है?",
    ])
    joined = " ".join(out)
    assert "LANGUAGE" not in joined and "[" not in joined
    assert out[0].startswith("बिल्कुल")
    assert out[-1] == "आपकी सबसे बड़ी ताकत क्या है?"


def test_tag_in_one_chunk_is_removed(monkeypatch):
    out = _sentences(monkeypatch, [
        "[LANGUAGE INSTRUCTION: Respond in English] That's good to hear, Rahul. Tell me more?",
    ])
    assert out == ["That's good to hear, Rahul.", "Tell me more?"]


def test_tag_at_end_is_removed(monkeypatch):
    out = _sentences(monkeypatch, ["Very nice, Rahul. ", "[LANGUAGE INSTRUCTION: Respond in English]"])
    assert out == ["Very nice, Rahul."]


def test_ordinary_brackets_still_spoken(monkeypatch):
    out = _sentences(monkeypatch, ["I worked on [a small] project. ", "It went well."])
    assert out == ["I worked on [a small] project.", "It went well."]
