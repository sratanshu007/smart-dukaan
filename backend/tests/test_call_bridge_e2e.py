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
    real database tools, electrical enquiry capture, WhatsApp follow-up, and notifications.
    """

    def __init__(self, model_name, voice_name, system_instruction, tool_ctx, callbacks) -> None:
        self.active_model = model_name
        self.system_instruction = system_instruction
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
            "Namaste! Shree DM Electric Company mein aapka swagat hai. Main shop ki AI assistant bol rahi hoon. Bataiye, main aapki kya help kar sakti hoon?"
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 1440)
        await self.callbacks.on_turn_complete()

        await asyncio.sleep(0.05)
        await self.callbacks.on_input_transcript(
            "Mujhe 20 LED panel lights chahiye 18 watts ki Philips ya Havells mein, aur 10 ceiling fans bhi chahiye."
        )

        # Real DB tool lookup
        found = await execute_gemini_tool(
            "search_products",
            {"query": "18W LED panel light"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event(
            "search_products",
            {"query": "18W LED panel light"},
            found,
        )

        # Save confirmed electrical enquiry + generate owner alerts
        enq = await execute_gemini_tool(
            "create_customer_enquiry",
            {
                "customer_name": "Rahul",
                "whatsapp_number": "+919876543210",
                "product_interested": "18W LED Panel Lights & Ceiling Fans",
                "brand_preference": "Philips or Havells",
                "quantity": 30,
                "quantity_text": "20 LED panel lights + 10 ceiling fans",
                "specifications": "18W LED Panel Lights",
                "delivery_location": "Kanpur",
                "requirement": "20x 18W LED panel lights (Philips/Havells) and 10 ceiling fans",
                "customer_confirmed": True,
                "follow_up_required": True,
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("create_customer_enquiry", {"customer_name": "Rahul"}, enq)

        # Attempt customer WhatsApp summary follow-up (gracefully records pending without fake claim)
        wa = await execute_gemini_tool(
            "send_customer_whatsapp_summary",
            {"whatsapp_number": "+919876543210", "enquiry_code": enq["enquiry_id"]},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("send_customer_whatsapp_summary", {"whatsapp_number": "+919876543210"}, wa)

        # Simulate barge-in interruption
        await self.callbacks.on_audio_24k(b"\x20\x03" * 1440)
        await asyncio.sleep(0.02)
        await self.callbacks.on_interrupted()

        await self.callbacks.on_input_transcript("Mujhe quotation executive se baat karni hai.")
        tr = await execute_gemini_tool(
            "transfer_to_manager",
            {"reason": "Customer asked for quotation executive", "urgency": "high"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("transfer_to_manager", {"reason": "Executive request"}, tr)
        await self.callbacks.on_output_transcript(
            "Maaf kijiye, hamari executive abhi live transfer ke liye available nahi hain, maine aapka callback schedule kar diya hai."
        )


def test_full_plivo_stream_websocket_call_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            ans = client.post(
                "/api/plivo/answer",
                data={"CallUUID": "e2e-call-500", "From": "+919876543210", "To": "+912240011223"},
            )
            assert ans.status_code == 200
            assert "<Stream" in ans.text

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
                pcm_frame = base64.b64encode(b"\x01\x00" * 320).decode("ascii")
                for _ in range(4):
                    ws.send_text(json.dumps({"event": "media", "media": {"payload": pcm_frame}}))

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

                time.sleep(0.15)
                ws.send_text(json.dumps({"event": "stop"}))

            time.sleep(0.2)
            assert any(e["event"] == "playAudio" for e in received_events)
            assert any(e["event"] == "clearAudio" for e in received_events)

            async def _check_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = (
                        await db.execute(
                            select(CallSession).where(CallSession.call_uuid == "e2e-call-500")
                        )
                    ).scalar_one()
                    assert sess.status == "completed"
                    assert sess.tool_calls_count == 4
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
                    assert enq.customer_confirmed is True
                    assert enq.brand_preference == "Philips or Havells"
                    assert enq.delivery_location == "Kanpur"
                    assert enq.whatsapp_summary_sent is False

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
                    assert len(notifs) == 3  # owner whatsapp + owner sms + customer whatsapp (pending)
                    assert all(n.status == "pending" for n in notifs)

            import asyncio as _asyncio

            _asyncio.run(_check_db())

    get_settings.cache_clear()
