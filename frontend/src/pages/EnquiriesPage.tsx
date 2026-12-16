import React, { useEffect, useState } from "react";
import { BellRing, RefreshCw, Send } from "lucide-react";
import { apiRequest } from "../api/client";
import type { CallbackRequest, CustomerEnquiry, NotificationDelivery } from "../types";
import { statusBadge } from "./OverviewPage";

export const EnquiriesPage: React.FC = () => {
  const [subTab, setSubTab] = useState<"enquiries" | "callbacks" | "notifications">("enquiries");
  const [enquiries, setEnquiries] = useState<CustomerEnquiry[]>([]);
  const [callbacks, setCallbacks] = useState<CallbackRequest[]>([]);
  const [notifications, setNotifications] = useState<NotificationDelivery[]>([]);
  const [feedback, setFeedback] = useState<string | null>(null);

  const loadAll = async () => {
    const [eRes, cRes, nRes] = await Promise.all([
      apiRequest<{ enquiries: CustomerEnquiry[] }>("/api/admin/enquiries"),
      apiRequest<{ callbacks: CallbackRequest[] }>("/api/admin/callbacks"),
      apiRequest<{ notifications: NotificationDelivery[] }>("/api/admin/notifications"),
    ]);
    setEnquiries(eRes.enquiries);
    setCallbacks(cRes.callbacks);
    setNotifications(nRes.notifications);
  };

  useEffect(() => {
    loadAll().catch(() => {});
  }, []);

  const updateEnquiryStatus = async (id: number, status: string) => {
    await apiRequest(`/api/admin/enquiries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
    await loadAll();
  };

  const updateCallbackStatus = async (id: number, status: string) => {
    await apiRequest(`/api/admin/callbacks/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
    await loadAll();
  };

  const retryNotification = async (id: number) => {
    setFeedback(null);
    const res = await apiRequest<{ notification: NotificationDelivery }>(
      `/api/admin/notifications/${id}/retry`,
      { method: "POST" }
    );
    setFeedback(
      `Delivery #${id} (${res.notification.channel}) status: ${res.notification.status}${
        res.notification.last_error ? ` — ${res.notification.last_error}` : ""
      }`
    );
    await loadAll();
  };

  const sendTestAlert = async () => {
    setFeedback(null);
    const res = await apiRequest<{
      enquiry: CustomerEnquiry;
      deliveries: NotificationDelivery[];
    }>("/api/admin/notifications/test", { method: "POST" });
    const summary = res.deliveries
      .map((d) => `${d.channel}: ${d.status}`)
      .join(", ");
    setFeedback(`Generated ${res.enquiry.enquiry_code} (${summary})`);
    await loadAll();
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Enquiries, Callbacks & Owner Notifications</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Customer enquiries captured on calls, human callback escalations, and WhatsApp / India DLT SMS delivery queue
          </p>
        </div>

        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn" onClick={() => loadAll().catch(() => {})}>
            <RefreshCw size={15} /> Refresh
          </button>
          <button className="btn btn-primary" onClick={() => sendTestAlert().catch(() => {})}>
            <BellRing size={15} /> Test Owner Alert
          </button>
        </div>
      </div>

      {feedback && (
        <div className="card card-pad" style={{ marginBottom: 14, padding: "10px 14px", background: "#f8fafc", fontSize: 13.5 }}>
          {feedback}
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <button
          className={`btn btn-sm ${subTab === "enquiries" ? "btn-primary" : ""}`}
          onClick={() => setSubTab("enquiries")}
        >
          Customer Enquiries ({enquiries.length})
        </button>
        <button
          className={`btn btn-sm ${subTab === "callbacks" ? "btn-primary" : ""}`}
          onClick={() => setSubTab("callbacks")}
        >
          Manager Callbacks ({callbacks.length})
        </button>
        <button
          className={`btn btn-sm ${subTab === "notifications" ? "btn-primary" : ""}`}
          onClick={() => setSubTab("notifications")}
        >
          Notification Queue ({notifications.length})
        </button>
      </div>

      {subTab === "enquiries" && (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Enquiry ID</th>
                  <th>Customer & Contact</th>
                  <th>Product, Brand & Specs</th>
                  <th>Delivery & Notes</th>
                  <th>Confirmation & WA</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {enquiries.length ? (
                  enquiries.map((e) => (
                    <tr key={e.id}>
                      <td style={{ fontWeight: 700 }}>{e.enquiry_code}</td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{e.customer_name}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          Ph: {e.phone_number || "N/A"}
                        </div>
                        {e.whatsapp_number && (
                          <div style={{ fontSize: 12, color: "var(--brand-teal)" }}>
                            WA: {e.whatsapp_number}
                          </div>
                        )}
                      </td>
                      <td style={{ maxWidth: 260 }}>
                        <div style={{ fontWeight: 600 }}>{e.product_interested}</div>
                        <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          Qty: {e.quantity_text || e.quantity}
                          {e.brand_preference ? ` · Brand: ${e.brand_preference}` : ""}
                        </div>
                        {e.specifications && (
                          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                            Specs: {e.specifications}
                          </div>
                        )}
                        {e.project_application && (
                          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                            Use: {e.project_application}
                          </div>
                        )}
                      </td>
                      <td style={{ maxWidth: 260 }}>
                        {e.delivery_location && (
                          <div style={{ fontSize: 12.5, fontWeight: 600 }}>
                            Location: {e.delivery_location}
                          </div>
                        )}
                        <div style={{ fontSize: 12.5 }}>{e.ai_summary || e.requirement}</div>
                        {e.additional_instructions && (
                          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                            Notes: {e.additional_instructions}
                          </div>
                        )}
                        <div style={{ fontSize: 12, color: "var(--brand-orange)", marginTop: 4 }}>
                          Action: {e.action_required}
                        </div>
                      </td>
                      <td>
                        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                          <span className={e.customer_confirmed ? "badge badge-success" : "badge badge-warning"}>
                            Confirmed: {e.customer_confirmed ? "Yes" : "No"}
                          </span>
                          <span className={e.whatsapp_summary_sent ? "badge badge-success" : "badge badge-muted"}>
                            WA Summary: {e.whatsapp_summary_sent ? "Yes" : "No"}
                          </span>
                          <span className={e.follow_up_required ? "badge badge-teal" : "badge badge-muted"}>
                            Follow-up: {e.follow_up_required ? "Yes" : "No"}
                          </span>
                          {(e.notifications || []).map((n) => (
                            <span key={n.id} className={statusBadge(n.status)} title={n.last_error || ""}>
                              {n.recipient_type === "customer" ? "cust-" : ""}
                              {n.channel}: {n.status}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        <select
                          className="select"
                          style={{ width: 150, padding: "5px 8px", fontSize: 12.5 }}
                          value={e.status}
                          onChange={(ev) => updateEnquiryStatus(e.id, ev.target.value)}
                        >
                          <option value="new">New</option>
                          <option value="callback_pending">Callback Pending</option>
                          <option value="contacted">Contacted</option>
                          <option value="converted">Converted</option>
                          <option value="closed">Closed</option>
                        </select>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      No customer enquiries yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === "callbacks" && (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Reason</th>
                  <th>Priority</th>
                  <th>Transfer Attempt</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {callbacks.length ? (
                  callbacks.map((cb) => (
                    <tr key={cb.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{cb.customer_name}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{cb.phone_number}</div>
                      </td>
                      <td style={{ maxWidth: 320 }}>
                        <div>{cb.reason}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          Preferred: {cb.preferred_time}
                        </div>
                      </td>
                      <td>
                        <span
                          className={
                            cb.priority === "urgent"
                              ? "badge badge-danger"
                              : "badge badge-warning"
                          }
                        >
                          {cb.priority}
                        </span>
                      </td>
                      <td style={{ fontSize: 12.5 }}>
                        {cb.transfer_attempted
                          ? `Yes (${cb.transfer_result || "attempted"})`
                          : "Direct callback request"}
                      </td>
                      <td>
                        <select
                          className="select"
                          style={{ width: 140, padding: "5px 8px", fontSize: 12.5 }}
                          value={cb.status}
                          onChange={(ev) => updateCallbackStatus(cb.id, ev.target.value)}
                        >
                          <option value="pending">Pending</option>
                          <option value="assigned">Assigned</option>
                          <option value="completed">Completed</option>
                          <option value="cancelled">Cancelled</option>
                        </select>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={5} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      No manager callback requests queued.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === "notifications" && (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Channel / Provider</th>
                  <th>Recipient</th>
                  <th>Formatted Owner Alert</th>
                  <th>Status</th>
                  <th>Retry</th>
                </tr>
              </thead>
              <tbody>
                {notifications.length ? (
                  notifications.map((n) => (
                    <tr key={n.id}>
                      <td>
                        <div style={{ fontWeight: 600, textTransform: "uppercase" }}>
                          {n.channel} ({n.recipient_type || "owner"})
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{n.provider}</div>
                      </td>
                      <td className="tabular">{n.recipient || "Not configured"}</td>
                      <td style={{ maxWidth: 380 }}>
                        <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: 12.5 }}>
                          {n.message_body}
                        </pre>
                        {n.last_error && (
                          <div style={{ marginTop: 6, fontSize: 12, color: "var(--danger)" }}>
                            Note: {n.last_error}
                          </div>
                        )}
                      </td>
                      <td>
                        <span className={statusBadge(n.status)}>{n.status}</span>
                        <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>
                          Attempts: {n.attempts}
                        </div>
                      </td>
                      <td>
                        <button
                          className="btn btn-sm"
                          onClick={() => retryNotification(n.id).catch(() => {})}
                        >
                          <Send size={13} /> Retry
                        </button>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={5} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      Notification delivery queue is empty.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
