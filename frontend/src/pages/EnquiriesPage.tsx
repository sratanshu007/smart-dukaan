import React, { useEffect, useState } from "react";
import { BellRing, PhoneOutgoing, RefreshCw, Send } from "lucide-react";
import { apiRequest } from "../api/client";
import type { OutboundCallDraft } from "../App";
import type { CallbackRequest, CustomerEnquiry, NotificationDelivery } from "../types";
import { statusBadge } from "./OverviewPage";

interface Props {
  onCallCustomer?: (draft: OutboundCallDraft) => void;
}

export const EnquiriesPage: React.FC<Props> = ({ onCallCustomer }) => {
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
          <h2 style={{ margin: 0, fontSize: 22 }}>Orders, Wholesale Leads, Complaints & Alerts</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Customer order bookings, bulk wholesale leads, support complaints, and WhatsApp / SMS owner notifications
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
          Orders, Leads & Complaints ({enquiries.length})
        </button>
        <button
          className={`btn btn-sm ${subTab === "callbacks" ? "btn-primary" : ""}`}
          onClick={() => setSubTab("callbacks")}
        >
          Sales & Support Callbacks ({callbacks.length})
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
                  <th>Ref ID & Type</th>
                  <th>Customer & Contact</th>
                  <th>Order / Product & Total</th>
                  <th>Delivery Address / Complaint</th>
                  <th>Confirmation & Alerts</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {enquiries.length ? (
                  enquiries.map((e) => {
                    const addrParts = [
                      e.delivery_location,
                      e.delivery_city,
                      e.delivery_state,
                      e.delivery_pincode,
                    ].filter(Boolean);
                    return (
                      <tr key={e.id}>
                        <td>
                          <div style={{ fontWeight: 700 }}>{e.enquiry_code}</div>
                          <span className={statusBadge(e.lead_category || "order")} style={{ marginTop: 4 }}>
                            {e.requirement_type || e.lead_category || "Order"}
                          </span>
                        </td>
                        <td>
                          <div style={{ fontWeight: 600 }}>{e.customer_name || "Customer"}</div>
                          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                            Ph: {e.phone_number || "Not provided"}
                          </div>
                          {e.business_name && (
                            <div style={{ fontSize: 12, color: "var(--brand-teal)" }}>
                              Biz: {e.business_name}
                            </div>
                          )}
                        </td>
                        <td style={{ maxWidth: 280 }}>
                          {e.order_items_json && e.order_items_json.length > 0 ? (
                            <div style={{ display: "grid", gap: 3 }}>
                              {e.order_items_json.map((it, idx) => (
                                <div key={idx} style={{ fontSize: 12.5 }}>
                                  <strong>{it.product}</strong> · {it.quantity} {it.unit}
                                  {it.delivery_by ? ` (${it.delivery_by})` : ""}
                                  {it.notes && (
                                    <span style={{ color: it.notes.includes("लिस्ट से बाहर") ? "#b45309" : "var(--text-muted)", marginLeft: 4 }}>
                                      [{it.notes}]
                                    </span>
                                  )}
                                </div>
                              ))}
                            </div>
                          ) : (
                            <>
                              <div style={{ fontWeight: 600 }}>{e.product_interested || "Distributor Item"}</div>
                              <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                                Qty: {e.quantity_text || e.quantity}
                                {e.order_purpose ? ` · ${e.order_purpose}` : ""}
                              </div>
                            </>
                          )}
                          {e.estimated_total_formatted && (
                            <div style={{ fontSize: 12.5, fontWeight: 700, color: "#15803d", marginTop: 2 }}>
                              CB Total (Incl. Tax): {e.estimated_total_formatted}
                            </div>
                          )}
                          {e.questions_to_answer && (
                            <div style={{ fontSize: 12, color: "#b45309", marginTop: 2 }}>
                              Question: {e.questions_to_answer}
                            </div>
                          )}
                        </td>
                        <td style={{ maxWidth: 280 }}>
                          {e.complaint_details && (
                            <div style={{ fontSize: 12.5, fontWeight: 600, color: "#b91c1c" }}>
                              Complaint: {e.complaint_details}
                              {e.order_reference ? ` (Order: ${e.order_reference})` : ""}
                            </div>
                          )}
                          {addrParts.length > 0 && (
                            <div style={{ fontSize: 12.5, marginTop: 2 }}>
                              <strong>Delivery:</strong> {addrParts.join(", ")}
                            </div>
                          )}
                          {!e.complaint_details && addrParts.length === 0 && (
                            <div style={{ fontSize: 12.5 }}>{e.ai_summary || e.requirement}</div>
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
                            style={{ width: 155, padding: "5px 8px", fontSize: 12.5 }}
                            value={e.status}
                            onChange={(ev) => updateEnquiryStatus(e.id, ev.target.value)}
                          >
                            <option value="new">New (Pending Confirm)</option>
                            <option value="callback_pending">Callback Pending</option>
                            <option value="confirmed">Team Confirmed</option>
                            <option value="contacted">Contacted</option>
                            <option value="converted">Dispatched / Closed</option>
                            <option value="closed">Resolved</option>
                          </select>
                          {onCallCustomer && e.phone_number && (
                            <button
                              className="btn btn-sm"
                              style={{ marginTop: 6, width: 155 }}
                              onClick={() =>
                                onCallCustomer({
                                  to_number: e.phone_number,
                                  customer_name: e.customer_name || "",
                                  distributor_city: e.delivery_city || e.delivery_location || "",
                                  call_purpose:
                                    e.lead_category === "wholesale_lead"
                                      ? "wholesale_followup"
                                      : e.lead_category === "custom_request"
                                      ? "custom_bakery_update"
                                      : "morning_order_call",
                                  context_note: `Follow up on ${e.enquiry_code}: ${e.product_interested || e.requirement}`,
                                  related_enquiry_id: e.id,
                                })
                              }
                            >
                              <PhoneOutgoing size={12} /> Call via AI
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      No customer orders, wholesale leads, or complaints recorded yet.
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
                  <th>Customer / Business</th>
                  <th>Reason / Details</th>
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
                          ? `Yes (${cb.transfer_result || "attempted"})`
                          : "Team Callback Request"}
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
                        {onCallCustomer && cb.phone_number && (
                          <button
                            className="btn btn-sm"
                            style={{ marginTop: 6, width: 140 }}
                            onClick={() =>
                              onCallCustomer({
                                to_number: cb.phone_number,
                                customer_name: cb.customer_name || "",
                                call_purpose: "callback_followup",
                                context_note: cb.reason,
                                related_enquiry_id: cb.enquiry_id,
                                related_callback_id: cb.id,
                              })
                            }
                          >
                            <PhoneOutgoing size={12} /> Call via AI
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={5} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                      No team callbacks or escalations queued.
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
