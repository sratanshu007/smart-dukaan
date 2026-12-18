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
    """Simulates a full SDZ Foods Products Bakery order booking phone call over Plivo WebSocket."""

    def __init__(
        self,
        model_name,
        voice_name,
        system_instruction,
        tool_ctx,
        callbacks,
        is_outbound=False,
    ) -> None:
        self.active_model = model_name
        self.system_instruction = system_instruction
        self.tool_ctx = tool_ctx
        self.callbacks = callbacks
        self.is_outbound = is_outbound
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
        await self.callbacks.on_input_transcript("Mujhe 2 box Chocolate Truffle Cake 500g order karna hai.")

        found = await execute_gemini_tool("search_products", {"query": "Chocolate Truffle"}, self.tool_ctx)
        await self.callbacks.on_tool_event("search_products", {"query": "Chocolate Truffle"}, found)

        tot = await execute_gemini_tool(
            "calculate_order_total",
            {"items": [{"product_name_or_sku": "SDZ-CAK-001", "quantity": 2}]},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("calculate_order_total", {"quantity": 2}, tot)

        order = await execute_gemini_tool(
            "create_customer_order",
            {
                "customer_name": "Neha Joshi",
                "product_name": "SDZ-CAK-001",
                "quantity": 2,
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
                    assert float(order.estimated_total_inr) == 990.0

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


class FakeOutboundCustomGeminiRunner(FakeOrderGeminiRunner):
    """Simulates an outgoing call checking custom bakery item (not in catalog) and noting it."""

    async def _simulate_call(self) -> None:
        assert self.is_outbound is True
        assert "OUTGOING CALL MODE" in self.system_instruction
        await asyncio.sleep(0.05)
        await self.callbacks.on_output_transcript(
            "Namaste Kunal Ji! Main SDZ Foods Products se aapki customer care executive bol rahi hoon."
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 960)
        await self.callbacks.on_turn_complete()

        await self.callbacks.on_input_transcript(
            "Haan, mujhe 3 kilo eggless mango rasmalai cake chahiye kal shaam 5 baje ke liye."
        )
        noted = await execute_gemini_tool(
            "note_customer_request",
            {
                "customer_name": "Kunal Kapoor",
                "requested_item": "3 kg Eggless Mango Rasmalai Cake",
                "quantity_text": "3 kg",
                "request_summary": "Wants custom 3 kg eggless mango rasmalai cake tomorrow 5 PM",
                "preferred_date_or_time": "Tomorrow 5 PM",
                "request_type": "custom_order",
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("note_customer_request", {"customer_name": "Kunal Kapoor"}, noted)
        await self.callbacks.on_output_transcript(
            "Ji, maine aapki custom cake request note kar li hai. Hamari bakery team aapse jald contact karegi."
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "custom_request", "reason": "Custom unlisted cake noted on outbound call"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "custom_request"}, end_res)
        await self.callbacks.on_turn_complete()


def test_outbound_call_notes_unlisted_custom_request_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    monkeypatch.setenv("PLIVO_AUTH_ID", "MA_TEST_OUTBOUND_12345")
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test_outbound_token_secret")
    monkeypatch.setenv("PLIVO_PHONE_NUMBER", "+912240011223")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://voice.sdzfoods.in")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SmartDukaan@2026")
    get_settings.cache_clear()

    class FakePlivoClient:
        class _Calls:
            @staticmethod
            def create(**kwargs):
                assert kwargs["from_"] == "+912240011223"
                assert kwargs["to_"] == "+919811199988"
                assert "/api/plivo/outbound-answer?outbound_call_id=" in kwargs["answer_url"]
                return {"request_uuid": "plivo-out-req-777", "message": "call fired"}

        calls = _Calls()

    with patch("app.services.plivo_service.plivo.RestClient", return_value=FakePlivoClient()), patch(
        "app.voice.call_bridge.GeminiLiveSessionRunner", FakeOutboundCustomGeminiRunner
    ), patch("app.services.summary_service._generate_gemini_summary", return_value=None):
        with TestClient(app) as client:
            tok = client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "SmartDukaan@2026"},
            ).json()["access_token"]
            auth = {"Authorization": f"Bearer {tok}"}

            created = client.post(
                "/api/admin/calls/outbound",
                headers=auth,
                json={
                    "to_number": "9811199988",
                    "customer_name": "Kunal Kapoor",
                    "call_purpose": "custom_bakery_update",
                    "context_note": "Follow up on custom bakery celebration order",
                },
            )
            assert created.status_code == 200
            body = created.json()
            assert body["initiated"] is True
            assert body["call"]["direction"] == "outbound"
            assert body["call"]["customer_phone"] == "+919811199988"
            out_id = body["call"]["id"]

            ans = client.post(
                f"/api/plivo/outbound-answer?outbound_call_id={out_id}",
                data={
                    "CallUUID": "plivo-out-live-uuid-777",
                    "RequestUUID": "plivo-out-req-777",
                    "From": "+912240011223",
                    "To": "+919811199988",
                },
            )
            assert ans.status_code == 200
            assert f"outbound_call_id={out_id}" in ans.text
            assert "direction=outbound" in ans.text

            with client.websocket_connect(
                f"/api/plivo/ws/stream?call_uuid=plivo-out-live-uuid-777&caller=%2B912240011223&called=%2B919811199988&direction=outbound&outbound_call_id={out_id}"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-out-stream-777",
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

            calls_out = client.get("/api/admin/calls?direction=outbound", headers=auth)
            assert calls_out.status_code == 200
            assert any(c["call_uuid"] == "plivo-out-live-uuid-777" for c in calls_out.json()["calls"])

            async def _check_out_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = await db.get(CallSession, out_id)
                    assert sess is not None
                    assert sess.direction == "outbound"
                    assert sess.customer_phone == "+919811199988"
                    assert sess.call_classification == "custom_request"
                    enq = (
                        await db.execute(
                            select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == out_id)
                        )
                    ).scalar_one()
                    assert enq.phone_number == "+919811199988"
                    assert enq.lead_category == "custom_request"
                    assert "Mango Rasmalai Cake" in enq.product_interested

            asyncio.run(_check_out_db())

    get_settings.cache_clear()
