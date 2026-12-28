import asyncio
import base64
import json
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import CallbackRequest, CallSession, CallTranscriptTurn, CustomerEnquiry, NotificationDelivery, StoreSetting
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
            "Main Priya bol rahi hoon, company ki customer care executive. "
            "Bataiye, aaj ka CB order note karoon ya kisi product ki jaankari chahiye?"
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 1440)
        await self.callbacks.on_turn_complete()

        await asyncio.sleep(0.05)
        await self.callbacks.on_input_transcript("Mujhe 2 CB Milk Rusk 300gm order karna hai kal ke liye.")

        found = await execute_gemini_tool("search_products", {"query": "Milk Rusk 300gm"}, self.tool_ctx)
        await self.callbacks.on_tool_event("search_products", {"query": "Milk Rusk 300gm"}, found)

        tot = await execute_gemini_tool(
            "calculate_order_total",
            {"items": [{"product_name_or_sku": "SDZ-DST-001", "quantity": 2, "unit": "CB"}]},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("calculate_order_total", {"quantity": 2}, tot)

        order = await execute_gemini_tool(
            "create_customer_order",
            {
                "customer_name": "Neha Joshi",
                "product_name": "SDZ-DST-001",
                "quantity": 2,
                "unit": "CB",
                "delivery_by": "Kal shaam",
                "order_purpose": "wholesale",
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
            async def _set_gemini_mode() -> None:
                async with AsyncSessionLocal() as db:
                    st = await db.get(StoreSetting, 1)
                    if st:
                        st.voice_engine_mode = "gemini_live"
                        await db.commit()

            asyncio.run(_set_gemini_mode())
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
                    assert float(order.estimated_total_inr) == 1550.0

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
    """Simulates a Priya daily morning distributor outgoing call logging catalog + out-of-list demand."""

    async def _simulate_call(self) -> None:
        assert self.is_outbound is True
        assert "Outbound Call Mode" in self.system_instruction
        assert "Kanpur" in self.system_instruction
        await asyncio.sleep(0.05)
        await self.callbacks.on_output_transcript(
            "गुड मॉर्निंग Kunal Kapoor जी! मैं प्रिया बोल रही हूँ SDZ Foods Products से। आपका दिन शुभ हो! आज के लिए कोई ऑर्डर है क्या?"
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 960)
        await self.callbacks.on_turn_complete()

        await self.callbacks.on_input_transcript(
            "Haan Priya ji, mujhe Milk Rusk 300gm ke 5 CB aur 3 CB Special Kesar Elaichi Toast kal ke liye bhejwa do."
        )
        order = await execute_gemini_tool(
            "create_customer_order",
            {
                "customer_name": "Kunal Kapoor",
                "city": "Kanpur",
                "order_items": [
                    {"product": "Milk Rusk 300gm", "quantity": 5, "unit": "CB", "delivery_by": "Tomorrow"},
                    {"product": "Special Kesar Elaichi Toast", "quantity": 3, "unit": "CB", "delivery_by": "Tomorrow"},
                ],
                "customer_confirmed": True,
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("create_customer_order", {"customer_name": "Kunal Kapoor"}, order)
        await self.callbacks.on_output_transcript(
            "Ji, maine aapki order details note kar li hain. Special Kesar Elaichi Toast list se bahar hai, team aapko rate confirm karegi."
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "order", "reason": "Morning distributor CB order collected"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "order"}, end_res)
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
            async def _set_gemini_mode2() -> None:
                async with AsyncSessionLocal() as db:
                    st = await db.get(StoreSetting, 1)
                    if st:
                        st.voice_engine_mode = "gemini_live"
                        await db.commit()

            asyncio.run(_set_gemini_mode2())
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
                    "distributor_city": "Kanpur",
                    "call_purpose": "morning_order_call",
                    "context_note": "Daily morning distributor order call",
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
                    assert sess.distributor_city == "Kanpur"
                    assert sess.report_json is not None
                    rep = sess.report_json
                    assert set(rep.keys()) == {
                        "date",
                        "distributor_name",
                        "city",
                        "call_status",
                        "order_received",
                        "order_items",
                        "callback_time",
                        "complaint",
                        "questions_to_answer",
                        "summary",
                    }
                    assert rep["distributor_name"] == "Kunal Kapoor"
                    assert rep["city"] == "Kanpur"
                    assert rep["call_status"] == "connected"
                    assert rep["order_received"] is True
                    assert len(rep["order_items"]) == 2
                    assert "लिस्ट से बाहर" in rep["order_items"][1]["notes"]
                    enq = (
                        await db.execute(
                            select(CustomerEnquiry).where(CustomerEnquiry.call_session_id == out_id)
                        )
                    ).scalar_one()
                    assert enq.phone_number == "+919811199988"
                    assert enq.lead_category == "order"
                    assert "Milk Rusk 300gm" in enq.product_interested

            asyncio.run(_check_out_db())

            async def _restore_free_mode() -> None:
                async with AsyncSessionLocal() as db:
                    st = await db.get(StoreSetting, 1)
                    if st:
                        st.voice_engine_mode = "free_demo"
                        await db.commit()

            asyncio.run(_restore_free_mode())

    get_settings.cache_clear()


def test_gemini_live_streams_deltas_and_flushes_input_before_reply(monkeypatch) -> None:
    """Verify partial transcript deltas stream live and caller speech commits before assistant reply ends."""
    from types import SimpleNamespace
    from app.tools.store_tools import ToolRuntimeContext
    from app.voice.gemini_live import GeminiLiveCallbacks, GeminiLiveSessionRunner

    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    get_settings.cache_clear()

    events: list[tuple[str, str]] = []

    async def _run() -> None:
        callbacks = GeminiLiveCallbacks(
            on_audio_24k=lambda _b: asyncio.sleep(0),
            on_turn_complete=lambda: _rec("turn_complete", ""),
            on_interrupted=lambda: _rec("interrupted", ""),
            on_input_transcript=lambda txt: _rec("in_commit", txt),
            on_output_transcript=lambda txt: _rec("out_commit", txt),
            on_tool_event=lambda _n, _a, _r: asyncio.sleep(0),
            on_session_error=lambda _e: asyncio.sleep(0),
            on_end_call_marker=lambda cls, _r: _rec("end_marker", cls),
            on_input_transcript_delta=lambda txt: _rec("in_delta", txt),
            on_output_transcript_delta=lambda txt: _rec("out_delta", txt),
        )

        async def _rec(kind: str, val: str) -> None:
            events.append((kind, val))

        runner = GeminiLiveSessionRunner(
            model_name="gemini-2.5-flash-native-audio-preview-12-2025",
            voice_name="Aoede",
            system_instruction="test",
            tool_ctx=ToolRuntimeContext(
                call_session_id=1,
                call_uuid="uuid-delta-1",
                caller_number="+919811100011",
                direction="outbound",
            ),
            callbacks=callbacks,
            is_outbound=True,
        )

        msgs = [
            SimpleNamespace(server_content=SimpleNamespace(input_transcription=SimpleNamespace(text="Mujhe ", finished=False))),
            SimpleNamespace(server_content=SimpleNamespace(input_transcription=SimpleNamespace(text="5 CB chahiye", finished=False))),
            SimpleNamespace(server_content=SimpleNamespace(output_transcription=SimpleNamespace(text="Ji "))),
            SimpleNamespace(server_content=SimpleNamespace(output_transcription=SimpleNamespace(text="zaroor! [END_CALL]"))),
            SimpleNamespace(server_content=SimpleNamespace(turn_complete=True)),
        ]

        class _FakeSession:
            async def receive(self):
                for m in msgs:
                    yield m

        await runner._receive_loop(_FakeSession())

    asyncio.run(_run())

    assert ("in_delta", "Mujhe") in events
    assert ("in_delta", "Mujhe 5 CB chahiye") in events
    # Caller speech commits BEFORE assistant delta streams, avoiding waiting for turn_complete
    assert events.index(("in_commit", "Mujhe 5 CB chahiye")) < events.index(("out_delta", "Ji"))
    assert ("out_delta", "Ji zaroor!") in events
    assert ("out_commit", "Ji zaroor!") in events
    assert ("end_marker", "ai_completed") in events
    assert ("turn_complete", "") in events
