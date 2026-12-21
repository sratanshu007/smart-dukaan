import React, { useEffect, useState } from "react";
import {
  Activity,
  Bell,
  LayoutDashboard,
  LogOut,
  Package,
  PhoneCall,
  Radio,
  Settings,
  Sparkles,
  Users,
} from "lucide-react";
import { apiRequest, clearToken, getToken, wsUrl } from "./api/client";
import { CallsPage } from "./pages/CallsPage";
import { DemoCallPage, type DemoCallDraft } from "./pages/DemoCallPage";
import { DiagnosticsPage } from "./pages/DiagnosticsPage";
import { DistributorsPage } from "./pages/DistributorsPage";
import { EnquiriesPage } from "./pages/EnquiriesPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ProductsPage } from "./pages/ProductsPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { SystemStatus } from "./types";

export interface OutboundCallDraft {
  to_number: string;
  customer_name: string;
  distributor_city?: string;
  distributor_id?: number | null;
  call_purpose: string;
  context_note: string;
  opening_line?: string;
  related_enquiry_id?: number | null;
  related_callback_id?: number | null;
}

type TabKey = "overview" | "demo" | "distributors" | "calls" | "enquiries" | "products" | "settings" | "diagnostics";

export const App: React.FC = () => {
  const [authedUser, setAuthedUser] = useState<string | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [tab, setTab] = useState<TabKey>("overview");
  const [selectedCallId, setSelectedCallId] = useState<number | null>(null);
  const [outboundDraft, setOutboundDraft] = useState<OutboundCallDraft | null>(null);
  const [demoDraft, setDemoDraft] = useState<DemoCallDraft | null>(null);
  const [dashboard, setDashboard] = useState<any>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);

  const openOutboundDialer = (draft: OutboundCallDraft) => {
    setOutboundDraft(draft);
    setTab("calls");
  };

  const openFreeDemo = (draft: DemoCallDraft) => {
    setDemoDraft(draft);
    setTab("demo");
  };

  const loadOverviewAndStatus = async () => {
    const [d, s] = await Promise.all([
      apiRequest<any>("/api/admin/dashboard"),
      apiRequest<SystemStatus>("/api/admin/status"),
    ]);
    setDashboard(d);
    setStatus(s);
  };

  useEffect(() => {
    const onUnauthorized = () => {
      setAuthedUser(null);
    };
    window.addEventListener("sd-unauthorized", onUnauthorized);
    if (getToken()) {
      apiRequest<{ username: string }>("/api/auth/me")
        .then((u) => setAuthedUser(u.username))
        .catch(() => clearToken())
        .finally(() => setCheckingAuth(false));
    } else {
      setCheckingAuth(false);
    }
    return () => window.removeEventListener("sd-unauthorized", onUnauthorized);
  }, []);

  useEffect(() => {
    if (!authedUser) return;
    loadOverviewAndStatus().catch(() => {});

    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(wsUrl("/api/admin/ws/events"));
      ws.onmessage = () => {
        loadOverviewAndStatus().catch(() => {});
      };
    } catch {
      // ignore ws init failure
    }
    const timer = window.setInterval(() => {
      loadOverviewAndStatus().catch(() => {});
    }, 15000);
    return () => {
      ws?.close();
      window.clearInterval(timer);
    };
  }, [authedUser]);

  if (checkingAuth) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", color: "var(--text-muted)" }}>
        Loading SDZ Foods Products Console...
      </div>
    );
  }

  if (!authedUser) {
    return <LoginPage onLoggedIn={(u) => setAuthedUser(u)} />;
  }

  const navItems: Array<{ key: TabKey; label: string; icon: React.ReactNode }> = [
    { key: "overview", label: "Overview", icon: <LayoutDashboard size={17} /> },
    { key: "demo", label: "Free Voice Demo (₹0)", icon: <Sparkles size={17} /> },
    { key: "distributors", label: "Distributors (Priya)", icon: <Users size={17} /> },
    { key: "calls", label: "Calls & JSON Reports", icon: <PhoneCall size={17} /> },
    { key: "enquiries", label: "CB Orders & Complaints", icon: <Bell size={17} /> },
    { key: "products", label: "CB Rate List", icon: <Package size={17} /> },
    { key: "settings", label: "Prompt & Free Settings", icon: <Settings size={17} /> },
    { key: "diagnostics", label: "Telephony & Audio", icon: <Radio size={17} /> },
  ];

  return (
    <div className="layout-shell">
      <aside className="sidebar">
        <div className="brand-box">
          <div className="brand-mark">SDZ</div>
          <div>
            <div className="font-display" style={{ fontWeight: 700, fontSize: 15, lineHeight: 1.2, color: "white" }}>
              SDZ Foods Products
            </div>
            <div style={{ fontSize: 11.5, color: "#94a3b8" }}>Priya AI Distributor Care</div>
          </div>
        </div>

        <nav style={{ flex: 1 }}>
          {navItems.map((item) => (
            <button
              key={item.key}
              className={`nav-item ${tab === item.key ? "active" : ""}`}
              onClick={() => setTab(item.key)}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div style={{ borderTop: "1px solid rgba(255,255,255,0.1)", paddingTop: 12 }}>
          <div style={{ fontSize: 12, color: "#94a3b8", padding: "0 10px 8px" }}>
            Signed in as <strong style={{ color: "white" }}>{authedUser}</strong>
          </div>
          <button
            className="nav-item"
            onClick={() => {
              clearToken();
              setAuthedUser(null);
            }}
          >
            <LogOut size={16} />
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 13 }}>
            <Activity size={16} color="#0f766e" />
            <span>
              <strong>Free Demo:</strong>{" "}
              <span style={{ color: "#0f766e", fontWeight: 600 }}>
                Ready (₹0 · {status?.free_voice?.selected_llm_provider || "auto"} + {status?.free_voice?.tts_provider === "browser_tts" ? "Browser TTS" : "Edge/Browser TTS"})
              </span>
            </span>
            <span style={{ color: "var(--border-strong)" }}>|</span>
            <span>
              <strong>Gemini:</strong>{" "}
              {status?.gemini.connected ? "Live Ready" : status?.gemini.status || "Optional"}
            </span>
            <span style={{ color: "var(--border-strong)" }}>|</span>
            <span>
              <strong>Plivo:</strong>{" "}
              {status?.plivo.connected
                ? status.plivo.compliance.plivo_number || "Connected"
                : status?.plivo.status || "Optional"}
            </span>
          </div>

          <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
            Priya AI Executive · SDZ Foods Products (Hindi · Hinglish · English)
          </div>
        </header>

        <main className="page-content">
          {tab === "overview" && (
            <OverviewPage
              dashboard={dashboard}
              status={status}
              onRefresh={() => loadOverviewAndStatus().catch(() => {})}
              onOpenCall={(id) => {
                setSelectedCallId(id);
                setTab("calls");
              }}
              onNavigate={(t) => setTab(t as TabKey)}
              onStartOutbound={() =>
                openOutboundDialer({
                  to_number: "",
                  customer_name: "",
                  distributor_city: "",
                  call_purpose: "morning_order_call",
                  context_note: "",
                })
              }
            />
          )}
          {tab === "demo" && (
            <DemoCallPage
              initialDraft={demoDraft}
              onClearDraft={() => setDemoDraft(null)}
              onOpenCallsTab={() => setTab("calls")}
            />
          )}
          {tab === "distributors" && (
            <DistributorsPage
              status={status}
              onOpenCallTab={() => setTab("calls")}
              onOpenFreeDemo={openFreeDemo}
            />
          )}
          {tab === "calls" && (
            <CallsPage
              selectedCallId={selectedCallId}
              onSelectCall={(id) => setSelectedCallId(id)}
              outboundDraft={outboundDraft}
              onClearOutboundDraft={() => setOutboundDraft(null)}
              status={status}
            />
          )}
          {tab === "enquiries" && <EnquiriesPage onCallCustomer={openOutboundDialer} />}
          {tab === "products" && <ProductsPage />}
          {tab === "settings" && <SettingsPage />}
          {tab === "diagnostics" && (
            <DiagnosticsPage
              status={status}
              onRefreshStatus={() => loadOverviewAndStatus().catch(() => {})}
            />
          )}
        </main>
      </div>
    </div>
  );
};

export default App;
