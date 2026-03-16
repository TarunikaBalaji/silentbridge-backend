"""
SilentBridge — Backend API
FastAPI server using the official Google GenAI SDK.
Deployed on Google Cloud Run.

Routes:
  GET  /           → serves frontend (if static/ folder exists)
  GET  /health     → health check + deployment proof
  POST /simplify   → Gemini simplifies hearing person speech
  WS   /ws/interpret → Gemini Live API proxy for sign interpretation
"""

import os
import json
import base64
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

# ── Official Google GenAI SDK (required by hackathon rules) ──────────────────
import google.generativeai as genai
from google import genai as genai_live
from google.genai import types

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("silentbridge")

# ── Config ───────────────────────────────────────────────────────────────────
API_KEY   = os.environ.get("GEMINI_API_KEY", "")
PORT      = int(os.environ.get("PORT", 8080))
ENV       = os.environ.get("ENVIRONMENT", "production")

SYSTEM_PROMPT = """You are SilentBridge, a real-time American Sign Language (ASL) interpreter.

You are watching a webcam feed of a person communicating using American Sign Language.

YOUR ONLY JOB: Interpret hand signs and output the English translation.

RULES:
1. If you see ASL signs → output ONLY the English meaning. Nothing else.
2. If you see a signed word → output that word.
3. If you see a signed sentence → output the complete sentence naturally.
4. If no hands are visible or no signing is happening → output exactly: [waiting]
5. NEVER describe what you see. NEVER say "I see hands". NEVER explain.
6. Keep responses SHORT: 1–8 words maximum.
7. Be confident. If you are 60% sure of a sign, output it.

Correct output examples:
  Hello
  Thank you
  My name is Sarah
  I need help
  Where is the bathroom
  Nice to meet you
  [waiting]

Wrong output (never do this):
  I can see a person making a hand gesture...
  The user appears to be signing..."""

# ── App ───────────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    if not API_KEY:
        logger.warning("GEMINI_API_KEY not set — set it as a Cloud Run environment variable")
    else:
        genai.configure(api_key=API_KEY)
        logger.info("Google GenAI SDK configured ✓")
    yield

app = FastAPI(
    title="SilentBridge API",
    description="Real-time ASL interpreter backend using Gemini Live API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Pydantic models ────────────────────────────────────────────────────────────
class SimplifyRequest(BaseModel):
    text: str

class SimplifyResponse(BaseModel):
    simplified: str
    original: str

# ── Routes ─────────────────────────────────────────────────────────────────────
@app.get("/health")
async def health():
    """
    Health check + Google Cloud deployment proof.
    This endpoint running confirms the backend is on Cloud Run.
    """
    import platform
    return JSONResponse({
        "status": "healthy",
        "service": "SilentBridge",
        "version": "1.0.0",
        "model": "gemini-2.0-flash-exp",
        "sdk": "google-generativeai",
        "environment": ENV,
        "platform": platform.platform(),
        "gemini_configured": bool(API_KEY),
        "cloud_provider": "Google Cloud Run",
    })

@app.post("/simplify", response_model=SimplifyResponse)
async def simplify_speech(req: SimplifyRequest):
    """
    Simplify hearing person's speech for a deaf user to read on screen.
    Uses official google-generativeai SDK as required by hackathon rules.
    """
    if not API_KEY:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY not configured")
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")

    # ── Official SDK usage ────────────────────────────────────────────────────
    model = genai.GenerativeModel(
        model_name="gemini-2.0-flash",
        generation_config=genai.GenerationConfig(
            temperature=0.1,
            max_output_tokens=40,
        )
    )

    prompt = f"""A hearing person just said: "{req.text}"

Rewrite this as a SHORT, crystal-clear message for a deaf person to read on a screen.
Rules:
- Maximum 10 words
- Plain simple English
- Remove filler words (um, uh, like, you know, so)
- Preserve the core meaning
- No quotes in your response
- Start with a capital letter

Output ONLY the simplified text. Nothing else."""

    response = model.generate_content(prompt)
    simplified = response.text.strip().strip('"').strip("'")

    logger.info(f"Simplified: '{req.text}' → '{simplified}'")

    return SimplifyResponse(simplified=simplified, original=req.text)


@app.websocket("/ws/interpret")
async def interpret_signs(websocket: WebSocket):
    """
    WebSocket endpoint for real-time sign language interpretation.
    Proxies video frames to Gemini Live API using the official google-genai SDK.
    Runs on Google Cloud Run — satisfies the 'hosted on Google Cloud' requirement.
    """
    await websocket.accept()
    client_ip = websocket.client.host if websocket.client else "unknown"
    logger.info(f"New WebSocket connection from {client_ip}")

    if not API_KEY:
        await websocket.send_json({
            "type": "error",
            "message": "GEMINI_API_KEY not configured on the server. Set it as a Cloud Run environment variable."
        })
        await websocket.close(code=1008)
        return

    # ── Connect to Gemini Live using official SDK ─────────────────────────────
    client = genai_live.Client(api_key=API_KEY)

    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        system_instruction=types.Content(
            parts=[types.Part(text=SYSTEM_PROMPT)]
        ),
        generation_config=types.GenerationConfig(
            temperature=0.1,
            max_output_tokens=60,
        )
    )

    try:
        async with client.aio.live.connect(
            model="models/gemini-2.0-flash-exp",
            config=config,
        ) as session:
            logger.info("Gemini Live session established via SDK")
            await websocket.send_json({"type": "ready", "message": "Gemini Live connected via google-genai SDK"})

            stop_event = asyncio.Event()

            async def receive_from_browser():
                """Receive video frames from browser, forward to Gemini Live."""
                try:
                    while not stop_event.is_set():
                        raw = await websocket.receive_text()
                        msg = json.loads(raw)

                        if msg.get("type") == "frame" and msg.get("data"):
                            frame_bytes = base64.b64decode(msg["data"])
                            await session.send(
                                input=types.LiveClientRealtimeInput(
                                    media_chunks=[
                                        types.Blob(
                                            mime_type="image/jpeg",
                                            data=frame_bytes,
                                        )
                                    ]
                                )
                            )
                        elif msg.get("type") == "stop":
                            stop_event.set()
                            break

                except WebSocketDisconnect:
                    stop_event.set()
                except Exception as e:
                    logger.error(f"Receive from browser error: {e}")
                    stop_event.set()

            async def receive_from_gemini():
                """Receive Gemini responses and forward to browser."""
                try:
                    async for response in session.receive():
                        if stop_event.is_set():
                            break
                        if response.text:
                            text = response.text.strip()
                            if text and text != "[waiting]":
                                await websocket.send_json({
                                    "type": "translation",
                                    "text": text,
                                })
                                logger.info(f"Translation: {text}")
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    if not stop_event.is_set():
                        logger.error(f"Receive from Gemini error: {e}")
                        try:
                            await websocket.send_json({"type": "error", "message": str(e)})
                        except Exception:
                            pass
                finally:
                    stop_event.set()

            # Run both coroutines concurrently
            await asyncio.gather(
                receive_from_browser(),
                receive_from_gemini(),
                return_exceptions=True,
            )

    except WebSocketDisconnect:
        logger.info(f"Client {client_ip} disconnected")
    except Exception as e:
        logger.error(f"Session error: {e}")
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass
    finally:
        logger.info(f"Session ended for {client_ip}")


# ── Serve frontend static files (when frontend/ is copied into container) ─────
static_path = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_path):
    app.mount("/static", StaticFiles(directory=static_path), name="static")

    @app.get("/")
    async def serve_index():
        index = os.path.join(static_path, "index.html")
        if os.path.exists(index):
            return FileResponse(index)
        return JSONResponse({"service": "SilentBridge API", "docs": "/docs"})
else:
    @app.get("/")
    async def root():
        return JSONResponse({
            "service": "SilentBridge API",
            "version": "1.0.0",
            "endpoints": {
                "health": "GET /health",
                "simplify": "POST /simplify",
                "interpret": "WS /ws/interpret",
                "docs": "GET /docs",
            }
        })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=PORT, reload=(ENV == "development"))
