"""
Main server — FastAPI app that serves the chat UI and runs the voice pipeline.

Endpoints:
  GET  /, /chat        → app UI (chat.html): pick a buddy, then talk
  GET  /health         → {"status": "ok"}
  GET  /api/buddies    → list of selectable buddies
  WS   /ws/{buddy_id}?lang=en|hi&name=… → voice pipeline (browser ↔ Deepgram ↔ LLM ↔ TTS)
"""

import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

load_dotenv()

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("token_server")

app = FastAPI(title="AI Voicebot")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup_event():
    import asyncio
    from src.voice_server import prewarm_cache
    logger.info("Scheduling voice cache pre-warming on startup...")
    asyncio.create_task(prewarm_cache())



@app.get("/")
@app.get("/chat")
async def chat_ui():
    chat_path = os.path.join(os.path.dirname(__file__), "chat.html")
    return FileResponse(chat_path, media_type="text/html")


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


@app.get("/api/buddies")
async def buddies():
    from src.buddies import public_buddies
    return JSONResponse(public_buddies())


@app.websocket("/ws/{buddy_id}")
async def voice_ws(
    websocket: WebSocket,
    buddy_id: str,
    lang: str = Query("en"),
    name: str = Query("", max_length=60),
):
    await websocket.accept()
    logger.info("WebSocket connected — buddy=%s lang=%s", buddy_id, lang)
    try:
        from src.voice_server import handle_voice_session
        await handle_voice_session(websocket, buddy_id, lang="hi" if lang == "hi" else "en", name=name)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.error("WebSocket error: %s", exc)
    finally:
        logger.info("WebSocket disconnected — buddy=%s", buddy_id)


if __name__ == "__main__":
    import uvicorn
    # Render, Railway, Fly etc. tell the app which port to use through PORT.
    port = int(os.getenv("PORT") or os.getenv("TOKEN_SERVER_PORT") or "8000")
    uvicorn.run("token_server:app", host="0.0.0.0", port=port, reload=False)
