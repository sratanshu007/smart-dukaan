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
        assert "Deific Digital" in spa.text

        # 5. Dashboard & Status
        dash = client.get("/api/admin/dashboard", headers=auth)
        assert dash.status_code == 200
        assert dash.json()["metrics"]["total_products"] >= 10
        assert "spam_filtered_calls" in dash.json()["metrics"]

        st = client.get("/api/admin/status", headers=auth)
        assert st.status_code == 200
        assert "gemini" in st.json() and "plivo" in st.json()

        # 6. Solutions CRUD supports zero-priced service entries & optional internal estimates
        created = client.post(
            "/api/admin/products",
            headers=auth,
            json={
                "sku": "DD-TEST-999",
                "name": "Custom ERP Dashboard",
                "brand": "Application",
                "model": "Web ERP",
                "category": "Custom Software",
                "price_inr": 0,
                "discount_percent": 0,
                "discount_label": "Custom Scope & Quote",
                "stock_quantity": 1,
            },
        )
        assert created.status_code == 200
        pid = created.json()["product"]["id"]
        assert created.json()["product"]["selling_price_inr"] == 0.0

        updated = client.patch(
            f"/api/admin/products/{pid}",
            headers=auth,
            json={"discount_label": "Milestone Based Scope"},
        )
        assert updated.status_code == 200
        assert updated.json()["product"]["discount_label"] == "Milestone Based Scope"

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

        # 8. Test notification pipeline cleanly creates DD- lead & records pending when external keys absent
        notif_test = client.post("/api/admin/notifications/test", headers=auth)
        assert notif_test.status_code == 200
        assert notif_test.json()["enquiry"]["enquiry_code"].startswith("DD-")
        assert len(notif_test.json()["deliveries"]) >= 1
        assert notif_test.json()["deliveries"][0]["status"] == "pending"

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
