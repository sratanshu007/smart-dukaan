import React from "react";
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckCircle2,
  PhoneForwarded,
  PhoneIncoming,
  PhoneMissed,
  Package,
  RefreshCw,
} from "lucide-react";
import type { CallSession, CallbackRequest, CustomerEnquiry, SystemStatus } from "../types";

interface DashboardData {
  metrics: {
    total_incoming_calls: number;
    active_calls: number;
    completed_calls: number;
    missed_calls: number;
    total_enquiries: number;
    pending_callbacks: number;
    pending_notifications: number;
    total_products: number;
  };
  active_calls: CallSession[];
  recent_calls: CallSession[];
  recent_enquiries: CustomerEnquiry[];
  recent_callbacks: CallbackRequest[];
}

interface Props {
  dashboard: DashboardData | null;
  status: SystemStatus | null;
  onRefresh: () => void;
  onOpenCall: (callId: number) => void;
  onNavigate: (tab: string) => void;
}

export const statusBadge = (st: string) => {
  const s = st.toLowerCase();
  if (s === "completed" || s === "sent" || s === "converted") return "badge badge-success";
  if (s === "in_progress" || s === "ringing" || s === "transferring" || s === "transferred")
    return "badge badge-teal";
  if (s === "pending" || s === "callback_pending" || s === "new") return "badge badge-warning";
  if (s === "missed" || s === "failed") return "badge badge-danger";
  return "badge badge-muted";
};

export const OverviewPage: React.FC<Props> = ({
  dashboard,
  status,
  onRefresh,
  onOpenCall,
  onNavigate,
}) => {
  const m = dashboard?.metrics;

  return (
    <div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 18,
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Operations Overview</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Live Plivo PSTN voice bridge, Gemini native audio sessions, enquiries, and India telecom readiness
          </p>
        </div>
        <button className="btn" onClick={onRefresh}>
          <RefreshCw size={15} /> Refresh Live Data
        </button>
      </div>

      {/* Live Connection Telemetry Bar */}
      <div
        className="card card-pad"
        style={{
          marginBottom: 20,
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
          gap: 14,
        }}
      >
        <div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}>
            GEMINI LIVE API
          </div>
          <div style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
            <span
              className={
                status?.gemini.connected ? "badge badge-success" : "badge badge-warning"
              }
            >
              {status?.gemini.connected ? "Connected" : status?.gemini.status || "Checking..."}
            </span>
            <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
              {status?.gemini.model}
            </span>
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}>
            PLIVO TELEPHONY
          </div>
          <div style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
            <span
              className={
                status?.plivo.connected ? "badge badge-success" : "badge badge-warning"
              }
            >
              {status?.plivo.connected ? "Authenticated" : status?.plivo.status || "Pending Setup"}
            </span>
            <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
              {status?.plivo.compliance.plivo_number || "No IN DID set"}
            </span>
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}>
            STORAGE & STATE
          </div>
          <div style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
            <span className="badge badge-info">
              {status?.database.backend === "postgresql" ? "PostgreSQL" : "SQLite Dev"}
            </span>
            <span
              className={status?.redis.connected ? "badge badge-success" : "badge badge-muted"}
            >
              {status?.redis.connected ? "Redis Live" : "In-Memory Cache"}
            </span>
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", fontWeight: 600 }}>
            AUDIO CODEC PIPELINE
          </div>
          <div style={{ marginTop: 6, fontSize: 12.5, color: "var(--text-secondary)" }}>
            <code>{status?.audio_bridge.plivo_stream_content_type || "audio/x-l16;rate=16000"}</code>
          </div>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="kpi-grid">
        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Incoming Calls</span>
            <PhoneIncoming size={17} color="#0f766e" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.total_incoming_calls ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.active_calls ?? 0} active right now
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Completed / Transferred</span>
            <Activity size={17} color="#15803d" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.completed_calls ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.missed_calls ?? 0} missed or failed
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Customer Enquiries</span>
            <Bell size={17} color="#ea580c" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.total_enquiries ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.pending_notifications ?? 0} owner alerts queued/pending
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Manager Callbacks</span>
            <PhoneForwarded size={17} color="#1d4ed8" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.pending_callbacks ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.total_products ?? 0} active catalogue items
          </div>
        </div>
      </div>

      {/* Active Calls Banner if any */}
      {dashboard && dashboard.active_calls.length > 0 && (
        <div
          className="card card-pad"
          style={{
            marginBottom: 20,
            borderColor: "#0d9488",
            background: "#f0fdfa",
          }}
        >
          <div style={{ fontWeight: 700, marginBottom: 10, color: "#0f766e" }}>
            Active Live Calls ({dashboard.active_calls.length})
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
            {dashboard.active_calls.map((c) => (
              <button
                key={c.id}
                className="btn"
                onClick={() => onOpenCall(c.id)}
                style={{ borderColor: "#99f6e4" }}
              >
                <span className="badge badge-teal">{c.status}</span>
                <strong>{c.caller_number}</strong>
                <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  {c.gemini_model_used}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* India Telecom & KYC Readiness */}
      {status && (
        <div className="card card-pad" style={{ marginBottom: 20 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 16 }}>India Telephony & KYC Compliance Checklist</h3>
            <button className="btn btn-sm" onClick={() => onNavigate("diagnostics")}>
              Open Readiness Console
            </button>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
            {status.plivo.compliance.india_requirements.map((req) => (
              <div
                key={req.code}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 10,
                  padding: 12,
                  background: "#f8fafc",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600, fontSize: 13.5 }}>
                  <AlertTriangle size={15} color="#b45309" />
                  {req.title}
                </div>
                <p style={{ margin: "6px 0 0", fontSize: 12.5, color: "var(--text-secondary)", lineHeight: 1.45 }}>
                  {req.detail}
                </p>
              </div>
            ))}
          </div>
          {status.plivo.compliance.number_series_warning && (
            <div className="badge badge-danger" style={{ marginTop: 12, borderRadius: 8, padding: "8px 12px" }}>
              {status.plivo.compliance.number_series_warning}
            </div>
          )}
        </div>
      )}

      {/* Recent Calls & Recent Enquiries */}
      <div className="split-grid">
        <div className="card">
          <div
            style={{
              padding: "16px 20px",
              borderBottom: "1px solid var(--border)",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <h3 style={{ margin: 0, fontSize: 16 }}>Recent Calls</h3>
            <button className="btn btn-sm" onClick={() => onNavigate("calls")}>
              View All
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Caller</th>
                  <th>Status</th>
                  <th>Duration</th>
                  <th>Summary</th>
                </tr>
              </thead>
              <tbody>
                {dashboard?.recent_calls.length ? (
                  dashboard.recent_calls.map((c) => (
                    <tr key={c.id} className="clickable" onClick={() => onOpenCall(c.id)}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{c.caller_number}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {c.detected_language}
                        </div>
                      </td>
                      <td>
                        <span className={statusBadge(c.status)}>{c.status}</span>
                      </td>
                      <td className="tabular">{c.duration_seconds}s</td>
                      <td style={{ maxWidth: 230, color: "var(--text-secondary)" }}>
                        {c.ai_summary || "Click to inspect transcript"}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={4} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                      No calls logged yet. Incoming Plivo calls will appear here live.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div
            style={{
              padding: "16px 20px",
              borderBottom: "1px solid var(--border)",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <h3 style={{ margin: 0, fontSize: 16 }}>Recent Enquiries</h3>
            <button className="btn btn-sm" onClick={() => onNavigate("enquiries")}>
              Manage Enquiries
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Customer</th>
                  <th>Product / Budget</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {dashboard?.recent_enquiries.length ? (
                  dashboard.recent_enquiries.map((e) => (
                    <tr key={e.id} className="clickable" onClick={() => onNavigate("enquiries")}>
                      <td style={{ fontWeight: 700 }}>{e.enquiry_code}</td>
                      <td>
                        <div>{e.customer_name}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{e.phone_number}</div>
                      </td>
                      <td>
                        <div>{e.product_interested}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {e.budget_formatted || "Budget N/A"}
                        </div>
                      </td>
                      <td>
                        <span className={statusBadge(e.status)}>{e.status}</span>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={4} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                      No customer enquiries captured yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Unused icon suppression helper */}
      <span style={{ display: "none" }}>
        <CheckCircle2 />
        <PhoneMissed />
        <Package />
      </span>
    </div>
  );
};
