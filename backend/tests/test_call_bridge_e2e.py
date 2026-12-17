import asyncio
import base64
import json
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import CallSession, CallTranscriptTurn, CustomerEnquiry, NotificationDelivery
from app.main import app
from app.tools.store_tools import execute_gemini_tool


class FakeGenuineLeadGeminiRunner:
    """Simulates a Deific Digital genuine business inquiry call + end_call execution."""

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
            "Hello! Thank you for calling Deific Digital. I am your AI Assistant. "
            "Could you please tell me what kind of application you want to build or what type of automation you need for your business?"
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 1440)
        await self.callbacks.on_turn_complete()

        await asyncio.sleep(0.05)
        await self.callbacks.on_input_transcript(
            "We need a custom CRM web dashboard with WhatsApp automation for our leads."
        )

        found = await execute_gemini_tool(
            "search_services",
            {"query": "WhatsApp automation CRM"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event(
            "search_services",
            {"query": "WhatsApp automation CRM"},
            found,
        )

        lead = await execute_gemini_tool(
            "save_business_lead",
            {
                "customer_name": "Rahul Mehta",
                "requirement_type": "Both",
                "application_or_automation_details": "Custom CRM Dashboard & WhatsApp Automation",
                "platform_target": "Web + WhatsApp Cloud API",
                "business_problem": "Leads tracked manually on Excel cause missed follow-ups",
                "expected_solution": "Auto-capture leads into CRM with WhatsApp notifications",
                "important_features": "Pipeline, team assignment, automated reminders",
                "requirement_summary": "Custom Web CRM with WhatsApp lead automation",
                "customer_confirmed": True,
                "callback_requested": True,
            },
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("save_business_lead", {"customer_name": "Rahul Mehta"}, lead)

        # Simulate barge-in interruption
        await self.callbacks.on_audio_24k(b"\x20\x03" * 1440)
        await asyncio.sleep(0.02)
        await self.callbacks.on_interrupted()

        await self.callbacks.on_output_transcript(
            "Thank you! I have noted your requirements. The Deific Digital team will contact you soon. Have a wonderful day!"
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "genuine_lead", "reason": "Confirmed business lead captured"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "genuine_lead"}, end_res)
        await self.callbacks.on_turn_complete()


class FakeSpamGeminiRunner(FakeGenuineLeadGeminiRunner):
    """Simulates a telemarketing spam call immediately rejected and terminated via end_call."""

    async def _simulate_call(self) -> None:
        await asyncio.sleep(0.05)
        await self.callbacks.on_output_transcript(
            "Hello! Thank you for calling Deific Digital. I am your AI Assistant."
        )
        await self.callbacks.on_audio_24k(b"\x10\x02" * 960)
        await self.callbacks.on_turn_complete()

        await self.callbacks.on_input_transcript(
            "Hi sir, we are calling from an insurance credit card promotional desk with an exclusive offer."
        )
        await self.callbacks.on_input_transcript("Please share your card details for activation.")
        await self.callbacks.on_output_transcript(
            "Thank you, but we are not interested at the moment. This is Deific Digital's business inquiry line."
        )
        end_res = await execute_gemini_tool(
            "end_call",
            {"call_classification": "telemarketing", "reason": "Promotional sales call"},
            self.tool_ctx,
        )
        await self.callbacks.on_tool_event("end_call", {"call_classification": "telemarketing"}, end_res)
        await self.callbacks.on_turn_complete()


def test_full_plivo_stream_websocket_lead_call_e2e(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeGenuineLeadGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            ans = client.post(
                "/api/plivo/answer",
                data={"CallUUID": "e2e-call-dd-500", "From": "+919876543210", "To": "+912240011223"},
            )
            assert ans.status_code == 200
            assert "<Stream" in ans.text

            received_events: list[dict] = []
            with client.websocket_connect(
                "/api/plivo/ws/stream?call_uuid=e2e-call-dd-500&caller=%2B919876543210"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-stream-dd-500",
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
                        raw = ws.receive_text()
                        evt = json.loads(raw)
                        received_events.append(evt)
                        if evt.get("event") == "checkpoint":
                            ws.send_text(
                                json.dumps({"event": "playedStream", "name": evt.get("name")})
                            )
                            break
                    except Exception:
                        break

                time.sleep(0.15)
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
                            select(CallSession).where(CallSession.call_uuid == "e2e-call-dd-500")
                        )
                    ).scalar_one()
                    assert sess.status == "completed"
                    assert sess.call_classification == "genuine_lead"
                    assert sess.ended_by_ai is True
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
                    assert enq.customer_name == "Rahul Mehta"
                    assert enq.enquiry_code.startswith("DD-")
                    assert enq.requirement_type == "Both"
                    assert enq.customer_confirmed is True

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

            asyncio.run(_check_db())

    get_settings.cache_clear()


def test_spam_telemarketing_end_call_creates_no_junk_lead(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    get_settings.cache_clear()

    with patch("app.voice.call_bridge.GeminiLiveSessionRunner", FakeSpamGeminiRunner), patch(
        "app.services.summary_service._generate_gemini_summary", return_value=None
    ):
        with TestClient(app) as client:
            with client.websocket_connect(
                "/api/plivo/ws/stream?call_uuid=e2e-spam-900&caller=%2B919800000001"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {
                                "streamId": "e2e-spam-stream",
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

            async def _check_spam_db() -> None:
                async with AsyncSessionLocal() as db:
                    sess = (
                        await db.execute(
                            select(CallSession).where(CallSession.call_uuid == "e2e-spam-900")
                        )
                    ).scalar_one()
                    assert sess.call_classification == "telemarketing"
                    assert sess.ended_by_ai is True
                    enq = (
                        await db.execute(
                            select(CustomerEnquiry).where(
                                CustomerEnquiry.call_session_id == sess.id
                            )
                        )
                    ).scalar_one_or_none()
                    assert enq is None

            asyncio.run(_check_spam_db())

    get_settings.cache_clear()
