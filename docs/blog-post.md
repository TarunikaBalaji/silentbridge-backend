---
title: "How I Built SilentBridge: Real-time Sign Language Interpreter with Gemini Live API"
published: true
description: "A technical walkthrough of building a bidirectional ASL ↔ Speech interpreter using Gemini 2.0 Flash Live API, FastAPI on Cloud Run, and Web Speech API."
tags: gemini, googlecloud, accessibility, webdev
cover_image: https://your-cover-image-url.png
canonical_url:
---

*I created this project for the Gemini Live Agent Challenge hackathon. #GeminiLiveAgentChallenge*

---

## The Problem I Wanted to Solve

70 million deaf people worldwide communicate primarily through sign language. Every time a deaf person interacts with a hearing person who doesn't know sign language — at a doctor's office, in a shop, at work — there's no bridge. Typing is slow. Professional interpreters are expensive and unavailable on demand.

I wanted to build something that actually worked in real life: a tool you could open on your phone, point the camera at someone signing, and have it speak their words aloud — instantly.

**SilentBridge** is that tool. Here's exactly how I built it.

---

## Architecture Overview

The system has two data flows:

**Flow 1 (Deaf → Hearing):** User signs at webcam → browser captures JPEG frames at ~1fps → WebSocket to Cloud Run backend → google-genai SDK proxies frames to Gemini Live API → text translation → Web Speech TTS speaks aloud

**Flow 2 (Hearing → Deaf):** Hearing person speaks → Web Speech Recognition → POST to Cloud Run → Gemini 2.0 Flash simplifies → plain text displayed on screen

The key design decision was to proxy through a Cloud Run backend rather than connecting the browser directly to Gemini. This was required by the hackathon (must use Google GenAI SDK), but it's also better architecture — it enables authentication, logging, and conversation context in the future.

---

## The Backend: FastAPI + Official Google GenAI SDK

The most important technical requirement: **use the official Google GenAI SDK**, not raw WebSocket connections.

```python
# backend/main.py
import google.generativeai as genai
from google import genai as genai_live
from google.genai import types

@app.websocket("/ws/interpret")
async def interpret_signs(websocket: WebSocket):
    await websocket.accept()

    client = genai_live.Client(api_key=API_KEY)

    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        system_instruction=types.Content(
            parts=[types.Part(text=SYSTEM_PROMPT)]
        ),
    )

    async with client.aio.live.connect(
        model="models/gemini-2.0-flash-exp",
        config=config,
    ) as session:
        await websocket.send_json({"type": "ready"})

        async def receive_from_browser():
            while True:
                msg = json.loads(await websocket.receive_text())
                if msg.get("type") == "frame":
                    await session.send(
                        input=types.LiveClientRealtimeInput(
                            media_chunks=[types.Blob(
                                mime_type="image/jpeg",
                                data=base64.b64decode(msg["data"])
                            )]
                        )
                    )

        async def receive_from_gemini():
            async for response in session.receive():
                if response.text and response.text.strip() != "[waiting]":
                    await websocket.send_json({
                        "type": "translation",
                        "text": response.text.strip()
                    })

        await asyncio.gather(receive_from_browser(), receive_from_gemini())
```

The `asyncio.gather()` pattern is critical — Gemini Live is fully duplex, meaning you need to send frames AND receive responses concurrently without blocking either direction.

---

## The System Prompt That Made It Work

Getting Gemini to output clean translations (not descriptions of what it sees) required careful prompt engineering:

```
You are SilentBridge, a real-time ASL interpreter.

RULES:
1. If you see ASL signs → output ONLY the English meaning.
2. If no signing → output: [waiting]
3. NEVER describe what you see. NEVER say "I see hands".
4. Max 8 words. Be confident — if 60% sure, output it.

Correct: "Hello" / "Thank you" / "Where is the bathroom"
Wrong: "I can see a person making a gesture..."
```

The key insight: Gemini's default behavior is to be descriptive and hedging. You need to force it into a strict output format by showing explicit examples of correct vs wrong output.

---

## Frame Rate: 1fps is Enough

I initially tried 5fps, but it caused rate limiting and unnecessary API costs. Sign language doesn't need high frame rates — signs are typically held for 0.5–2 seconds. 1fps (one frame every 900ms) gives excellent accuracy for most signs while keeping costs minimal.

```javascript
// frontend/index.html
frameTimer = setInterval(() => {
    ctx.drawImage(video, 0, 0, 640, 480);
    const b64 = canvas.toDataURL('image/jpeg', 0.6).split(',')[1];
    ws.send(JSON.stringify({ type: 'frame', data: b64 }));
}, 900); // ~1.1fps
```

JPEG quality at 0.6 (60%) reduces payload size by ~60% vs. uncompressed, with no visible quality loss for sign recognition.

---

## The Reverse Direction: Simplifying Speech for Deaf Users

The hearing → deaf flow uses Gemini 2.0 Flash to simplify natural speech:

```python
@app.post("/simplify")
async def simplify_speech(req: SimplifyRequest):
    model = genai.GenerativeModel("gemini-2.0-flash")
    prompt = f"""A hearing person said: "{req.text}"
    Rewrite as max 10 plain English words for a deaf person to read.
    Remove filler words. Preserve core meaning. Output ONLY the text."""
    response = model.generate_content(prompt)
    return {"simplified": response.text.strip()}
```

This is triggered after every final speech recognition result, giving the deaf user a clean, easy-to-read version of what's being said.

---

## Deploying to Google Cloud Run

Cloud Run was perfect for this: auto-scales to zero (no idle costs), handles WebSocket connections natively, and the free tier covers thousands of sessions per month.

```bash
gcloud run deploy silentbridge-api \
  --source ./backend \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars "GEMINI_API_KEY=${GEMINI_API_KEY}" \
  --memory 512Mi \
  --timeout 300
```

The `--timeout 300` flag is important — WebSocket sessions for sign language interpretation can last several minutes, and the default Cloud Run timeout of 60 seconds would disconnect users.

I also set up GitHub Actions for CI/CD, so every push to `main` automatically deploys:

```yaml
# .github/workflows/deploy.yml
- name: Deploy to Cloud Run
  run: |
    gcloud run deploy silentbridge-api \
      --source ./backend \
      --set-env-vars "GEMINI_API_KEY=${{ secrets.GEMINI_API_KEY }}"
```

---

## What Surprised Me

**Gemini Live API is incredibly responsive.** Latency from frame submission to text response is typically 200–500ms — fast enough to feel real-time in normal conversation.

**Web Speech API quality has improved dramatically.** Chrome's built-in TTS voices (especially Google's neural voices) sound natural enough that I didn't need any paid TTS service.

**The UX challenge is harder than the technical challenge.** Getting Gemini to output clean translations required more iteration than the WebSocket architecture. The system prompt is doing a lot of heavy lifting.

---

## What's Next

- MediaPipe hand landmark overlay for visual feedback
- ISL, BSL, and other sign language variants
- Mobile app (Flutter wrapper)
- Firestore for conversation history / context

---

## Resources

- [GitHub Repository](YOUR_GITHUB_URL)
- [Live Demo](YOUR_FIREBASE_URL)
- [Gemini Live API docs](https://ai.google.dev/api/live)
- [Cloud Run quickstart](https://cloud.google.com/run/docs/quickstarts)
- [google-genai Python SDK](https://github.com/googleapis/python-genai)

---

*This project was built for the Gemini Live Agent Challenge. If you're building with Gemini Live API, feel free to reach out — happy to compare notes.*

#GeminiLiveAgentChallenge #Gemini #GoogleCloud #Accessibility #WebDev
