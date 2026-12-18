import asyncio
import base64
import json
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import CallbackRequest, CallSession, CallTranscriptTurn, CustomerEnquiry, NotificationDelivery
from app.main import app
from app.tools.store_tools import execute_gemini_tool


class FakeOrderGeminiRunner:
    """Simulates a full SDZ Foods Products order booking phone call over Plivo WebSocket."""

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
            "Namaste! SDZ Foods Products mein aapka swagat hai. "
            "Main aapki customer care executive hoon. Batayein, main aapki kya sahayata kar sakti hoon?"
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 1440)
        await self.callbacks.on_turn_complete()

        await asyncio.sleep(0.05)
        await self.callbacks.on_input_transcript("Mujhe 4 packet SDZ Haldi Powder 500g order karna hai.")

        found = await execute_gemini_tool("search_products", {"query": "Haldi"}, self.tool_ctx)
        await self.callbacks.on_tool_event("search_products", {"query": "Haldi"}, found)

        tot = await execute_gemini_tool(
            "calculate_order_total",
            {"items": [{"product_name_or_sku": "SDZ-SPC-001", "quantity": 4}]},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("calculate_order_total", {"quantity": 4}, tot)

        order = await execute_gemini_tool(
            "create_customer_order",
            {
                "customer_name": "Neha Joshi",
                "product_name": "SDZ-SPC-001",
                "quantity": 4,
                "order_purpose": "personal",
                "delivery_address": "18/4 Gomti Nagar",
                "city": "Lucknow",
                "state": "Uttar Pradesh",
                "pincode": "226010",
                "customer_confirmed": True,
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("create_customer_order", {"customer_name": "Neha Joshi"}, order)

        # Simulate barge-in interruption
        await self.callbacks.on_audio_24k(b"\x20\x03" * 1440)
        await asyncio.sleep(0.02)
        await self.callbacks.on_interrupted()

        await self.callbacks.on_output_transcript(
            "Ji, maine aapki order details note kar li hain. SDZ Foods Products se judne ke liye aapka bahut-bahut dhanyavaad."
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "order", "reason": "Confirmed order booking logged"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "order"}, end_res)
        await self.callbacks.on_turn_complete()


class FakeComplaintGeminiRunner(FakeOrderGeminiRunner):
    """Simulates a customer complaint call handled empathetically and logged with urgent callback."""

    async def _simulate_call(self) -> None:
        await asyncio.sleep(0.05)
        await self.callbacks.on_output_transcript(
            "Namaste! SDZ Foods Products mein aapka swagat hai."
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 960)
        await self.callbacks.on_turn_complete()

        await self.callbacks.on_input_transcript("Mera pichhla order packet damaged aaya hai.")
        cmp = await execute_gemini_tool(
            "log_customer_complaint",
            {
                "customer_name": "Vikram Singh",
                "order_reference": "SDZ-10001",
                "complaint_details": "Outer oil bottle cap leaked in transit.",
                "priority": "urgent",
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("log_customer_complaint", {"customer_name": "Vikram Singh"}, cmp)
        await self.callbacks.on_output_transcript(
            "Ji, aapko hui pareshani ke liye humein khed hai. Main aapki complaint note kar rahi hoon, hamari team is par aapse jald contact karegi."
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "complaint", "reason": "Customer complaint logged"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "complaint"}, end_res)
        await self.callbacks.on_turn_complete()


def test_full_plivo_stream_websocket_order_call_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeOrderGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            ans = client.post(
                "/api/plivo/answer",
                data={"CallUUID": "e2e-sdz-order-500", "From": "+919876543210", "To": "+912240011223"},
            )
            assert ans.status_code == 200
            assert "<Stream" in ans.text

            received_events: list[dict] = []
            with client.websocket_connect(
                "/api/plivo/ws/stream?call_uuid=e2e-sdz-order-500&caller=%2B919876543210"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-sdz-stream",
                                "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": 16000},
                            },
                        }
                    )
                )
                pcm_frame = base64.b64encode(b"\x01\x00" * 320).decode("ascii")
                for _ in range(4):
                    ws.send_text(json.dumps({"event": "media", "media": {"payload": pcm_frame}}))

                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    try:
                        evt = json.loads(ws.receive_text())
                        received_events.append(evt)
                        if evt.get("event") == "checkpoint":
                            ws.send_text(
                                json.dumps({"event": "playedStream", "name": evt.get("name")})
                            )
                            break
                    except Exception:
                        break

                try:
                    ws.send_text(json.dumps({"event": "stop"}))
                except Exception:
                    pass

            time.sleep(0.25)
            assert any(e["event"] == "playAudio" for e in received_events)
            assert any(e["event"] == "clearAudio" for e in received_events)

            async def _check_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = (
                        await db.execute(
                            select(CallSession).where(CallSession.call_uuid == "e2e-sdz-order-500")
                        )
                    ).scalar_one()
                    assert sess.status == "completed"
                    assert sess.call_classification == "order"
                    assert sess.ended_by_ai is True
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

                    order = (
                        await db.execute(
                            select(CustomerEnquiry).where(
                                CustomerEnquiry.call_session_id == sess.id
                            )
                        )
                    ).scalar_one()
                    assert order.customer_name == "Neha Joshi"
                    assert order.enquiry_code.startswith("SDZ-")
                    assert order.lead_category == "order"
                    assert order.delivery_city == "Lucknow"
                    assert float(order.estimated_total_inr) == 560.0

                    notifs = list(
                        (
                            await db.execute(
                                select(NotificationDelivery).where(
                                    NotificationDelivery.enquiry_id == order.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(notifs) == 2
                    assert all(n.status == "pending" for n in notifs)

            asyncio.run(_check_db())

    get_settings.cache_clear()


def test_complaint_call_logs_urgent_callback_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeComplaintGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            with client.websocket_connect(
                "/api/plivo/ws/stream?call_uuid=e2e-sdz-cmp-900&caller=%2B919800000002"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-cmp-stream",
                                "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": 16000},
                            },
                        }
                    )
                )
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    try:
                        evt = json.loads(ws.receive_text())
                        if evt.get("event") == "checkpoint":
                            ws.send_text(
                                json.dumps({"event": "playedStream", "name": evt.get("name")})
                            )
                            break
                    except Exception:
                        break
                try:
                    ws.send_text(json.dumps({"event": "stop"}))
                except Exception:
                    pass

            time.sleep(0.25)

            async def _check_cmp_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = (
                        await db.execute(
                            select(CallSession).where(CallSession.call_uuid == "e2e-sdz-cmp-900")
                        )
                    ).scalar_one()
                    assert sess.call_classification == "complaint"
                    assert sess.ended_by_ai is True
                    enq = (
                        await db.execute(
                            select(CustomerEnquiry).where(
                                CustomerEnquiry.call_session_id == sess.id
                            )
                        )
                    ).scalar_one()
                    assert enq.lead_category == "complaint"
                    assert enq.order_reference == "SDZ-10001"
                    cb = (
                        await db.execute(
                            select(CallbackRequest).where(
                                CallbackRequest.call_session_id == sess.id
                            )
                        )
                    ).scalar_one()
                    assert cb.priority == "urgent"

            asyncio.run(_check_cmp_db())

    get_settings.cache_clear()
