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
          <h2 style={{ margin: 0, fontSize: 22 }}>Business Leads, Owner Messages & Alerts</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Internal Lead Checklist (Application / Automation / Owner Messages), callback queue, and WhatsApp / SMS owner alerts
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
          Leads & Messages ({enquiries.length})
        </button>
        <button
          className={`btn btn-sm ${subTab === "callbacks" ? "btn-primary" : ""}`}
          onClick={() => setSubTab("callbacks")}
        >
          Owner Callbacks ({callbacks.length})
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
                  <th>Lead ID & Type</th>
                  <th>Customer & Contact</th>
                  <th>App / Automation Checklist</th>
                  <th>Problem, Solution & Message</th>
                  <th>Confirmation & Alerts</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {enquiries.length ? (
                  enquiries.map((e) => (
                    <tr key={e.id}>
                      <td>
                        <div style={{ fontWeight: 700 }}>{e.enquiry_code}</div>
                        <span
                          className={
                            e.lead_category === "owner_message" || e.requirement_type === "Owner Message"
                              ? "badge badge-teal"
                              : "badge badge-info"
                          }
                          style={{ marginTop: 4 }}
                        >
                          {e.requirement_type || "Lead"}
                        </span>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{e.customer_name || "Not provided"}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          Ph: {e.phone_number || "Not provided"}
                        </div>
                        {e.alternate_phone && (
                          <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                            Alt: {e.alternate_phone}
                          </div>
                        )}
                        {e.email && (
                          <div style={{ fontSize: 12, color: "var(--brand-teal)" }}>
                            {e.email}
                          </div>
                        )}
                      </td>
                      <td style={{ maxWidth: 260 }}>
                        <div style={{ fontWeight: 600 }}>{e.product_interested || "General Inquiry"}</div>
                        {e.platform_target && (
                          <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                            Platform/Tools: {e.platform_target}
                          </div>
                        )}
                        {(e.important_features || e.specifications) && (
                          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                            Features: {e.important_features || e.specifications}
                          </div>
                        )}
                        {e.current_workflow_tools && (
                          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                            Current Workflow: {e.current_workflow_tools}
                          </div>
                        )}
                      </td>
                      <td style={{ maxWidth: 280 }}>
                        {e.customer_message && (
                          <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--brand-teal)" }}>
                            Message for Owner: "{e.customer_message}"
                          </div>
                        )}
                        {e.business_problem && (
                          <div style={{ fontSize: 12, marginTop: 2 }}>
                            <strong>Problem:</strong> {e.business_problem}
                          </div>
                        )}
                        {e.expected_solution && (
                          <div style={{ fontSize: 12, marginTop: 2 }}>
                            <strong>Expected:</strong> {e.expected_solution}
                          </div>
                        )}
                        {!e.business_problem && !e.expected_solution && !e.customer_message && (
                          <div style={{ fontSize: 12.5 }}>{e.ai_summary || e.requirement}</div>
                        )}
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
                          <span className={e.callback_requested ? "badge badge-teal" : "badge badge-muted"}>
                            Callback: {e.callback_requested ? "Yes" : "No"}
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
                          <option value="qualified">Qualified</option>
                          <option value="converted">Converted</option>
                          <option value="closed">Closed</option>
                        </select>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      No leads or owner messages yet.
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
                  <th>Caller</th>
                  <th>Message / Reason</th>
                  <th>Priority</th>
                  <th>Routing</th>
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
                          ? `Transfer (${cb.transfer_result || "attempted"})`
                          : "Owner Message / Callback"}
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
                      No owner callback requests queued.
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
