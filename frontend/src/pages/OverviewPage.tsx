import React from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  Package,
  PhoneForwarded,
  PhoneIncoming,
  PhoneMissed,
  PhoneOutgoing,
  RefreshCw,
} from "lucide-react";
import type { CallSession, CallbackRequest, CustomerEnquiry, SystemStatus } from "../types";

interface DashboardData {
  metrics: {
    total_incoming_calls: number;
    incoming_calls?: number;
    outgoing_calls?: number;
    active_calls: number;
    completed_calls: number;
    missed_calls: number;
    orders_count?: number;
    custom_requests_count?: number;
    wholesale_leads_count?: number;
    complaints_count?: number;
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
  onStartOutbound: () => void;
}

export const statusBadge = (st: string) => {
  const s = st.toLowerCase();
  if (s === "completed" || s === "sent" || s === "converted" || s === "confirmed" || s === "order")
    return "badge badge-success";
  if (
    s === "in_progress" ||
    s === "ringing" ||
    s === "initiating" ||
    s === "transferring" ||
    s === "transferred" ||
    s === "wholesale_lead" ||
    s === "inbound"
  )
    return "badge badge-teal";
  if (s === "pending" || s === "queued" || s === "callback_pending" || s === "new" || s === "custom_request" || s === "outbound")
    return "badge badge-warning";
  if (s === "missed" || s === "failed" || s === "complaint")
    return "badge badge-danger";
  return "badge badge-muted";
};

export const OverviewPage: React.FC<Props> = ({
  dashboard,
  status,
  onRefresh,
  onOpenCall,
  onNavigate,
  onStartOutbound,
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
          <h2 style={{ margin: 0, fontSize: 22 }}>SDZ Foods Products — Priya AI Distributor &amp; Order Desk</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Daily morning distributor calling (Priya), CB/Carton order capture, out-of-list item logging, complaints &amp; post-call JSON owner reports
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-primary" onClick={onStartOutbound}>
            <PhoneOutgoing size={15} /> Make Outgoing Call
          </button>
          <button className="btn" onClick={onRefresh}>
            <RefreshCw size={15} /> Refresh Live Data
          </button>
        </div>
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
            <span>Total Voice Calls (In / Out)</span>
            <PhoneIncoming size={17} color="#0f766e" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.total_incoming_calls ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.incoming_calls ?? 0} in · {m?.outgoing_calls ?? 0} out · {m?.active_calls ?? 0} active
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Orders & Custom Requests</span>
            <Bell size={17} color="#15803d" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {(m?.orders_count ?? 0) + (m?.custom_requests_count ?? 0)}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.orders_count ?? 0} orders · {m?.custom_requests_count ?? 0} custom noted · {m?.total_products ?? 0} bakery items
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Wholesale & Bulk Leads</span>
            <PhoneForwarded size={17} color="#0f766e" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.wholesale_leads_count ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.pending_callbacks ?? 0} pending sales/support callbacks
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", color: "var(--text-muted)", fontSize: 13 }}>
            <span>Customer Complaints</span>
            <AlertTriangle size={17} color="#b91c1c" />
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, marginTop: 8 }}>
            {m?.complaints_count ?? 0}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            {m?.pending_notifications ?? 0} owner alerts queued · {m?.missed_calls ?? 0} missed calls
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

      {/* Recent Calls & Recent Orders/Leads/Complaints */}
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
            <h3 style={{ margin: 0, fontSize: 16 }}>Recent Customer Calls</h3>
            <button className="btn btn-sm" onClick={() => onNavigate("calls")}>
              View All
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Caller</th>
                  <th>Type</th>
                  <th>Duration</th>
                  <th>Summary</th>
                </tr>
              </thead>
              <tbody>
                {dashboard?.recent_calls.length ? (
                  dashboard.recent_calls.map((c) => (
                    <tr key={c.id} className="clickable" onClick={() => onOpenCall(c.id)}>
                      <td>
                        <div style={{ fontWeight: 600 }}>
                          {c.customer_phone || c.caller_number}
                          {c.customer_name ? ` (${c.customer_name})` : ""}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)", display: "flex", gap: 6, alignItems: "center", marginTop: 2 }}>
                          <span className={statusBadge(c.direction)} style={{ padding: "1px 6px" }}>
                            {c.direction === "outbound" ? "Outgoing" : "Incoming"}
                          </span>
                          <span>{c.detected_language} · {c.status}</span>
                        </div>
                      </td>
                      <td>
                        <span className={statusBadge(c.call_classification || c.status)}>
                          {c.call_classification || c.status}
                        </span>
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
            <h3 style={{ margin: 0, fontSize: 16 }}>Recent Orders, Wholesale & Complaints</h3>
            <button className="btn btn-sm" onClick={() => onNavigate("enquiries")}>
              Manage All
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Customer</th>
                  <th>Order / Details</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {dashboard?.recent_enquiries.length ? (
                  dashboard.recent_enquiries.map((e) => (
                    <tr key={e.id} className="clickable" onClick={() => onNavigate("enquiries")}>
                      <td style={{ fontWeight: 700 }}>{e.enquiry_code}</td>
                      <td>
                        <div>{e.customer_name || "Customer"}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {e.phone_number || "No phone"}
                        </div>
                      </td>
                      <td>
                        <div>{e.product_interested}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {e.requirement_type || e.lead_category}
                          {e.estimated_total_formatted ? ` · ${e.estimated_total_formatted}` : ""}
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
                      No customer orders, wholesale leads, or complaints yet.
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
