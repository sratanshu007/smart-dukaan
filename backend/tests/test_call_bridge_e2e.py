import asyncio
import base64
import json
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import CallSession, CallTranscriptTurn, CustomerEnquiry, NotificationDelivery
from app.main import app
from app.tools.store_tools import execute_gemini_tool


class FakeGeminiRunner:
    """
    Test double for the Gemini Live WebSocket transport while exercising
    the real CallBridge, AudioBridgeTranscoder, OutboundAudioPacer,
    real SQLite/PostgreSQL database tools, enquiry capture, and notifications.
    """

    def __init__(self, model_name, voice_name, system_instruction, tool_ctx, callbacks) -> None:
        self.active_model = model_name
        self.tool_ctx = tool_ctx
        self.callbacks = callbacks
        self._task: asyncio.Task | None = None
        self._audio_frames_seen = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._simulate_call())

    async def wait_connected(self, timeout: float = 10.0) -> bool:
        return True

    async def send_audio_pcm16(self, pcm16_16khz: bytes) -> None:
        self._audio_frames_seen += 1

    async def send_text_prompt(self, text: str) -> None:
        pass

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _simulate_call(self) -> None:
        await asyncio.sleep(0.05)
        await self.callbacks.on_output_transcript(
            "Namaste! Smart Dukaan mein aapka swagat hai. Main Smart Dukaan ka AI customer-care assistant hoon. Aapko kis product ya service ke baare mein jaankari chahiye?"
        )
        # Emit 60ms of 24kHz PCM16 audio -> transcoded to 16kHz playAudio frames
        await self.callbacks.on_audio_24k(b"\x10\x02" * 1440)
        await self.callbacks.on_turn_complete()

        await asyncio.sleep(0.05)
        await self.callbacks.on_input_transcript("20 hazaar ke andar koi achha Samsung phone hai?")

        # Real DB tool call via store_tools
        rec = await execute_gemini_tool(
            "recommend_products",
            {"category_or_need": "smartphone", "max_budget_inr": 20000, "brand_preference": "Samsung"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event(
            "recommend_products",
            {"category_or_need": "smartphone", "max_budget_inr": 20000, "brand_preference": "Samsung"},
            rec,
        )

        # Save real enquiry + generate owner notifications
        enq = await execute_gemini_tool(
            "create_customer_enquiry",
            {
                "customer_name": "Rahul",
                "product_interested": "Samsung Galaxy M35 5G (128GB)",
                "budget_inr": 20000,
                "requirement": "Wants a 5G Samsung phone under 20,000",
                "callback_requested": True,
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("create_customer_enquiry", {"customer_name": "Rahul"}, enq)

        # Simulate barge-in interruption
        await self.callbacks.on_audio_24k(b"\x20\x03" * 1440)
        await asyncio.sleep(0.02)
        await self.callbacks.on_interrupted()

        await self.callbacks.on_input_transcript("Mujhe manager se baat karni hai.")
        tr = await execute_gemini_tool(
            "transfer_to_manager",
            {"reason": "Customer asked for store manager", "urgency": "high"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("transfer_to_manager", {"reason": "Manager request"}, tr)
        await self.callbacks.on_output_transcript(
            "Maaf kijiye, manager abhi live transfer ke liye available nahi hain, maine aapka callback schedule kar diya hai."
        )


def test_full_plivo_stream_websocket_call_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            # 1. Plivo incoming call webhook
            ans = client.post(
                "/api/plivo/answer",
                data={"CallUUID": "e2e-call-500", "From": "+919876543210", "To": "+912240011223"},
            )
            assert ans.status_code == 200
            assert "<Stream" in ans.text

            # 2. Plivo WebSocket bidirectional media stream
            received_events: list[dict] = []
            with client.websocket_connect(
                "/api/plivo/ws/stream?call_uuid=e2e-call-500&caller=%2B919876543210"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-stream-500",
                                "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": 16000},
                            },
                        }
                    )
                )
                # Stream 16kHz PCM16 caller audio frames
                pcm_frame = base64.b64encode(b"\x01\x00" * 320).decode("ascii")
                for _ in range(4):
                    ws.send_text(json.dumps({"event": "media", "media": {"payload": pcm_frame}}))

                # Wait until all simulated turns and clearAudio complete
                import time

                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    try:
                        raw = ws.receive_text()
                        evt = json.loads(raw)
                        received_events.append(evt)
                        if any(e["event"] == "clearAudio" for e in received_events):
                            break
                    except Exception:
                        break

                # Give background tool turn (transfer_to_manager) a moment to complete before stop
                time.sleep(0.15)
                ws.send_text(json.dumps({"event": "stop"}))

            # Give server-side WebSocket finally block a moment to commit finalize_call_session
            time.sleep(0.2)
            assert any(e["event"] == "playAudio" for e in received_events)
            assert any(e["event"] == "clearAudio" for e in received_events)

            # 3. Verify call, transcripts, enquiry, and pending owner alerts persisted
            async def _check_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = (
                        await db.execute(
                            select(CallSession).where(CallSession.call_uuid == "e2e-call-500")
                        )
                    ).scalar_one()
                    assert sess.status == "completed"
                    assert sess.tool_calls_count == 3
                    assert sess.ai_summary

                    turns = list(
                        (
                            await db.execute(
                                select(CallTranscriptTurn).where(
                                    CallTranscriptTurn.call_session_id == sess.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(turns) >= 4

                    enq = (
                        await db.execute(
                            select(CustomerEnquiry).where(
                                CustomerEnquiry.call_session_id == sess.id
                            )
                        )
                    ).scalar_one()
                    assert enq.customer_name == "Rahul"
                    assert enq.enquiry_code.startswith("SD-")

                    notifs = list(
                        (
                            await db.execute(
                                select(NotificationDelivery).where(
                                    NotificationDelivery.enquiry_id == enq.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(notifs) == 2
                    assert all(n.status == "pending" for n in notifs)

            import asyncio as _asyncio

            _asyncio.run(_check_db())

    get_settings.cache_clear()
