import asyncio
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import CallSession, CallTranscriptTurn, StoreSetting
from app.main import app
from app.services.summary_service import finalize_call_session
from app.voice.prompts import build_outbound_opening_line, build_smart_dukaan_system_instruction


def _auth_headers(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "SmartDukaan@2026"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_photo_and_pdf_upload_extraction_calling_and_call_result_sync(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SmartDukaan@2026")
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("PLIVO_AUTH_ID", "test_plivo")
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test_token")
    monkeypatch.setenv("PLIVO_PHONE_NUMBER", "+918065585429")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.onrender.com")
    get_settings.cache_clear()

    mock_gemini_result = (
        {
            "document_summary": "Pending dealer payment sheet with 2 parties in UP.",
            "suggested_call_topic": "Pending invoice payment & order confirmation",
            "contacts": [
                {
                    "name": "Gupta Enterprises",
                    "phone": "98765 43210",
                    "city": "Lucknow",
                    "topic_or_purpose": "Pending Invoice INV-402 Rs 18,500",
                    "details": {"invoice": "INV-402", "pending_amount": "₹18,500", "due": "30 Dec"},
                    "notes": "Follow up on INV-402 payment due 30 Dec",
                },
                {
                    "name": "Gupta Enterprises",
                    "phone": "+91 9876543210",
                    "city": "Lucknow",
                    "topic_or_purpose": "Also ask for Milk Rusk order",
                    "details": {"last_order": "10 CB"},
                    "notes": "Duplicate phone row should merge cleanly",
                },
                {
                    "name": "Verma Kirana",
                    "phone": "09811122334",
                    "city": "Kanpur",
                    "topic_or_purpose": "New rate list verification",
                    "details": {"pending_amount": "₹0"},
                    "notes": "Confirm delivery schedule",
                },
            ],
        },
        "gemini-2.5-flash",
    )

    req_counter = 100

    async def _fake_plivo_outbound(**_kwargs):
        nonlocal req_counter
        req_counter += 1
        return {"initiated": True, "request_uuid": f"plivo-doc-call-{req_counter}"}

    with (
        patch(
            "app.services.document_extractor._extract_with_gemini",
            new=AsyncMock(return_value=mock_gemini_result),
        ),
        patch(
            "app.api.admin.initiate_plivo_outbound_call",
            new=_fake_plivo_outbound,
        ),
        patch("app.services.summary_service._generate_gemini_summary", return_value=None),
        TestClient(app) as client,
    ):
        auth = _auth_headers(client)

        # 1. Invalid extension rejected cleanly
        bad_res = client.post(
            "/api/admin/documents/extract",
            headers=auth,
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        )
        assert bad_res.status_code == 400

        # 2. Upload fake PNG image of handwritten/printed sheet
        up = client.post(
            "/api/admin/documents/extract",
            headers=auth,
            data={"title": "Dec Payment Photo", "call_topic": "Pending invoice & order"},
            files={"file": ("payment-list.png", b"\x89PNG\r\n\x1a\nfakepng", "image/png")},
        )
        assert up.status_code == 200, up.text
        body = up.json()
        camp = body["campaign"]
        contacts = body["contacts"]
        assert camp["title"] == "Dec Payment Photo"
        assert camp["extractor_used"] == "gemini-2.5-flash"
        assert camp["total_contacts"] == 2  # Duplicate phone merged cleanly
        c1 = contacts[0]
        c2 = contacts[1]
        assert c1["phone_number"] == "+919876543210"
        assert c1["extracted_data"]["invoice"] == "INV-402"
        assert c1["extracted_data"]["last_order"] == "10 CB"
        assert c2["phone_number"] == "+919811122334"

        # 3. Edit extracted contact before dialing
        ed = client.patch(
            f"/api/admin/documents/contacts/{c1['id']}",
            headers=auth,
            json={"notes": "Urgent INV-402 ₹18,500 clearance today"},
        )
        assert ed.status_code == 200
        assert "18,500" in ed.json()["contact"]["notes"]

        # 4. Initiate single call on contact 1
        call_res = client.post(
            f"/api/admin/documents/contacts/{c1['id']}/call",
            headers=auth,
        )
        assert call_res.status_code == 200, call_res.text
        call_data = call_res.json()["call"]
        call_id = call_data["id"]
        assert call_data["outbound_purpose"] == "document_campaign"
        assert call_data["document_contact_id"] == c1["id"]
        assert "INV-402" in call_data["outbound_context"]

        # 5. Simulate spoken conversation + finalize_call_session -> must sync back to DocumentContact
        async def _complete_doc_call() -> None:
            async with AsyncSessionLocal() as db:
                sess = await db.get(CallSession, call_id)
                assert sess is not None
                sess.status = "in_progress"
                db.add(
                    CallTranscriptTurn(
                        call_session_id=call_id,
                        speaker="assistant",
                        text="Namaste Gupta Enterprises ji! Pending invoice INV-402 ke baare mein call kiya tha.",
                    )
                )
                db.add(
                    CallTranscriptTurn(
                        call_session_id=call_id,
                        speaker="caller",
                        text="Ji haan, aaj shaam tak 18500 transfer kar denge.",
                    )
                )
                await db.commit()
            await finalize_call_session(call_id, final_status="completed", hangup_cause="NORMAL_CLEARING")

        asyncio.run(_complete_doc_call())

        # 6. Verify document detail now displays call status, outcome & kis baat ki summary
        detail = client.get(f"/api/admin/documents/{camp['id']}", headers=auth)
        assert detail.status_code == 200
        d_c1 = detail.json()["contacts"][0]
        assert d_c1["call_status"] == "completed"
        assert d_c1["last_call_session_id"] == call_id
        assert "18500" in d_c1["last_call_summary"]
        assert d_c1["call_session"] is not None
        assert d_c1["call_session"]["report_json"] is not None

        # 7. Call remaining pending contact via call-all (inline mode)
        batch = client.post(
            f"/api/admin/documents/{camp['id']}/call-all",
            headers=auth,
            json={"delay_seconds": 0, "only_pending": True, "background": False},
        )
        assert batch.status_code == 200
        assert batch.json()["total_attempted"] == 1
        assert batch.json()["initiated_count"] == 1
        assert batch.json()["results"][0]["contact_id"] == c2["id"]

        # 8. List & Delete campaign cleanup
        listed = client.get("/api/admin/documents", headers=auth)
        assert listed.status_code == 200
        assert any(x["id"] == camp["id"] for x in listed.json()["campaigns"])

        deleted = client.delete(f"/api/admin/documents/{camp['id']}", headers=auth)
        assert deleted.status_code == 200


def test_offline_csv_pdf_fallback_and_document_prompt(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SmartDukaan@2026")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    csv_content = (
        "Name,Phone,City,Reason\n"
        "Rohan Traders,9822334455,Agra,Pending bill 12000\n"
        "Meena Store,+91 9833445566,Noida,Order confirmation 5 CB\n"
    ).encode("utf-8")

    with TestClient(app) as client:
        auth = _auth_headers(client)
        up = client.post(
            "/api/admin/documents/extract",
            headers=auth,
            data={"call_topic": "Bill payment follow-up"},
            files={"file": ("contacts.csv", csv_content, "text/csv")},
        )
        assert up.status_code == 200
        contacts = up.json()["contacts"]
        assert len(contacts) == 2
        assert contacts[0]["phone_number"] == "+919822334455"
        assert contacts[1]["phone_number"] == "+919833445566"

        opening = build_outbound_opening_line(
            company_name="SDZ Foods Products",
            customer_name="Rohan Traders",
            outbound_purpose="document_campaign",
            outbound_context="Call Topic / Objective: Pending bill 12000",
            agent_name="प्रिया",
        )
        assert "Rohan Traders" in opening
        assert "Pending bill 12000" in opening

        async def _check_prompt() -> None:
            async with AsyncSessionLocal() as db:
                store = await db.get(StoreSetting, 1)
                prompt = build_smart_dukaan_system_instruction(
                    store,
                    caller_number="+919822334455",
                    direction="outbound",
                    customer_name="Rohan Traders",
                    outbound_purpose="document_campaign",
                    outbound_context="Specific Purpose for this Number: Pending bill Rs 12000",
                )
                assert "Pending bill Rs 12000" in prompt

        asyncio.run(_check_prompt())
        client.delete(f"/api/admin/documents/{up.json()['campaign']['id']}", headers=auth)
