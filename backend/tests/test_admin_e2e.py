from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


def test_admin_auth_dashboard_products_settings_and_spa(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SmartDukaan@2026")
    get_settings.cache_clear()

    with TestClient(app) as client:
        # 1. Public health check
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # 2. Admin routes reject unauthenticated access
        assert client.get("/api/admin/dashboard").status_code == 401

        # 3. Login works and issues JWT
        login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "SmartDukaan@2026"},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}

        # 4. Built React SPA is served on root /
        spa = client.get("/")
        assert spa.status_code == 200
        assert "SDZ Foods Products" in spa.text

        # 5. Dashboard & Status
        dash = client.get("/api/admin/dashboard", headers=auth)
        assert dash.status_code == 200
        assert dash.json()["metrics"]["total_products"] == 11
        assert "orders_count" in dash.json()["metrics"]
        assert "wholesale_leads_count" in dash.json()["metrics"]
        assert "complaints_count" in dash.json()["metrics"]

        # 5b. Distributors CRUD & batch calling validation
        dist_create = client.post(
            "/api/admin/distributors",
            headers=auth,
            json={
                "name": "Sharma Traders",
                "phone_number": "9811122334",
                "city": "Kanpur",
                "area": "Transport Nagar",
                "preferred_call_time": "09:00 AM",
                "notes": "Regular Milk Rusk 300gm distributor",
            },
        )
        assert dist_create.status_code == 200
        did = dist_create.json()["distributor"]["id"]
        assert dist_create.json()["distributor"]["phone_number"] == "+919811122334"

        dist_list = client.get("/api/admin/distributors", headers=auth)
        assert dist_list.status_code == 200
        assert len(dist_list.json()["distributors"]) == 1

        dist_upd = client.patch(
            f"/api/admin/distributors/{did}",
            headers=auth,
            json={"city": "Lucknow"},
        )
        assert dist_upd.status_code == 200
        assert dist_upd.json()["distributor"]["city"] == "Lucknow"

        st = client.get("/api/admin/status", headers=auth)
        assert st.status_code == 200
        assert "gemini" in st.json() and "plivo" in st.json()

        # 6. Product CRUD recalculates discounted INR price accurately
        created = client.post(
            "/api/admin/products",
            headers=auth,
            json={
                "sku": "SDZ-TEST-999",
                "name": "SDZ Sugar-Free Almond Cookies 300g",
                "brand": "SDZ Bakery",
                "model": "300g Airtight Jar",
                "category": "Cookies & Biscuits",
                "price_inr": 200,
                "discount_percent": 10,
                "discount_label": "Approved Bakery Deal",
                "stock_quantity": 50,
            },
        )
        assert created.status_code == 200
        pid = created.json()["product"]["id"]
        assert created.json()["product"]["selling_price_inr"] == 180.0

        updated = client.patch(
            f"/api/admin/products/{pid}",
            headers=auth,
            json={"discount_percent": 20},
        )
        assert updated.status_code == 200
        assert updated.json()["product"]["selling_price_inr"] == 160.0

        deleted = client.delete(f"/api/admin/products/{pid}", headers=auth)
        assert deleted.status_code == 200

        # 7. Store & AI settings update including new shop knowledge base fields
        settings_upd = client.patch(
            "/api/admin/settings",
            headers=auth,
            json={
                "manager_available": False,
                "gemini_voice": "Aoede",
                "official_whatsapp_number": "+919876543210",
                "payment_options": "UPI, NEFT, Cash, GST Billing",
            },
        )
        assert settings_upd.status_code == 200
        assert settings_upd.json()["settings"]["gemini_voice"] == "Aoede"
        assert settings_upd.json()["settings"]["official_whatsapp_number"] == "+919876543210"

        # Restore manager_available=True
        client.patch(
            "/api/admin/settings",
            headers=auth,
            json={"manager_available": True, "gemini_voice": "Kore"},
        )

        # 8. Test notification pipeline cleanly creates SDZ- order & records pending when external keys absent
        notif_test = client.post("/api/admin/notifications/test", headers=auth)
        assert notif_test.status_code == 200
        assert notif_test.json()["enquiry"]["enquiry_code"].startswith("SDZ-")
        assert len(notif_test.json()["deliveries"]) >= 1
        assert notif_test.json()["deliveries"][0]["status"] == "pending"

        # 8b. Outbound call requires Plivo credentials cleanly (returns 400 without faking success)
        monkeypatch.setenv("PLIVO_AUTH_ID", "")
        monkeypatch.setenv("PLIVO_AUTH_TOKEN", "")
        get_settings.cache_clear()
        missing_out = client.post(
            "/api/admin/calls/outbound",
            headers=auth,
            json={"to_number": "+919811122233", "customer_name": "Test Customer"},
        )
        assert missing_out.status_code == 400
        assert "PLIVO" in missing_out.json()["detail"]
        batch_missing = client.post(
            "/api/admin/distributors/call-batch",
            headers=auth,
            json={"delay_seconds": 0},
        )
        assert batch_missing.status_code == 200
        assert batch_missing.json()["total_attempted"] == 1
        assert batch_missing.json()["failed_count"] == 1
        assert "PLIVO" in (batch_missing.json()["results"][0]["error"] or "")

        dist_del = client.delete(f"/api/admin/distributors/{did}", headers=auth)
        assert dist_del.status_code == 200
        assert "outgoing_calls" in dash.json()["metrics"]
        assert "custom_requests_count" in dash.json()["metrics"]

    # 9. Cloud PostgreSQL (Neon/libpq) URL & sslmode/channel_binding + RENDER_EXTERNAL_URL normalization
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:pass@ep-green.neon.tech/neondb?sslmode=require&channel_binding=require",
    )
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://smart-dukaan-qi81.onrender.com")
    get_settings.cache_clear()
    s = get_settings()
    assert s.normalized_database_url == "postgresql+asyncpg://user:pass@ep-green.neon.tech/neondb"
    assert s.database_requires_ssl is True
    assert s.normalized_public_base_url == "https://smart-dukaan-qi81.onrender.com"
    assert s.ws_public_base_url == "wss://smart-dukaan-qi81.onrender.com"

    get_settings.cache_clear()
