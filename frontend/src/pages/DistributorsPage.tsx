import React, { useEffect, useState } from "react";
import { Edit3, PhoneCall, PhoneOutgoing, Plus, Sparkles, Trash2, Users, X } from "lucide-react";
import { apiRequest } from "../api/client";
import type { Distributor, SystemStatus } from "../types";
import type { DemoCallDraft } from "./DemoCallPage";
import { statusBadge } from "./OverviewPage";

interface Props {
  status?: SystemStatus | null;
  onOpenCallTab: () => void;
  onOpenFreeDemo?: (draft: DemoCallDraft) => void;
}

const EMPTY_DIST = {
  name: "",
  phone_number: "",
  city: "",
  area: "",
  preferred_call_time: "09:30 AM",
  notes: "",
};

export const DistributorsPage: React.FC<Props> = ({ status, onOpenCallTab, onOpenFreeDemo }) => {
  const [distributors, setDistributors] = useState<Distributor[]>([]);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Distributor | null>(null);
  const [form, setForm] = useState(EMPTY_DIST);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [callingBatch, setCallingBatch] = useState(false);
  const [callingSingleId, setCallingSingleId] = useState<number | null>(null);

  const loadDistributors = async () => {
    const res = await apiRequest<{ distributors: Distributor[] }>("/api/admin/distributors");
    setDistributors(res.distributors);
  };

  useEffect(() => {
    loadDistributors().catch(() => {});
  }, []);

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_DIST);
    setError(null);
    setModalOpen(true);
  };

  const openEdit = (d: Distributor) => {
    setEditing(d);
    setForm({
      name: d.name,
      phone_number: d.phone_number,
      city: d.city,
      area: d.area,
      preferred_call_time: d.preferred_call_time || "09:30 AM",
      notes: d.notes || "",
    });
    setError(null);
    setModalOpen(true);
  };

  const saveDistributor = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (editing) {
        await apiRequest(`/api/admin/distributors/${editing.id}`, {
          method: "PATCH",
          body: JSON.stringify(form),
        });
      } else {
        await apiRequest("/api/admin/distributors", {
          method: "POST",
          body: JSON.stringify(form),
        });
      }
      setModalOpen(false);
      await loadDistributors();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save distributor");
    }
  };

  const removeDistributor = async (id: number) => {
    if (!window.confirm("Remove this distributor from active morning calling list?")) return;
    await apiRequest(`/api/admin/distributors/${id}`, { method: "DELETE" });
    await loadDistributors();
  };

  const callSingle = async (d: Distributor) => {
    setCallingSingleId(d.id);
    setFeedback(null);
    setError(null);
    try {
      const res = await apiRequest<{ initiated: boolean; opening_line_preview?: string }>(
        `/api/admin/distributors/${d.id}/call`,
        { method: "POST" }
      );
      setFeedback(
        `Priya AI morning call initiated to ${d.name} (${d.phone_number}). Greeting: ${res.opening_line_preview || ""}`
      );
      await loadDistributors();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to call distributor");
    } finally {
      setCallingSingleId(null);
    }
  };

  const callBatch = async () => {
    setCallingBatch(true);
    setFeedback(null);
    setError(null);
    try {
      const res = await apiRequest<{
        total_attempted: number;
        initiated_count: number;
        failed_count: number;
        results: Array<{ distributor_name: string; initiated: boolean; error: string | null }>;
      }>("/api/admin/distributors/call-batch", {
        method: "POST",
        body: JSON.stringify({
          distributor_ids: selectedIds.length ? selectedIds : null,
          delay_seconds: 2,
        }),
      });
      const failedMsgs = res.results
        .filter((r) => !r.initiated)
        .map((r) => `${r.distributor_name}: ${r.error}`)
        .slice(0, 3)
        .join(" | ");
      setFeedback(
        `Batch complete: ${res.initiated_count}/${res.total_attempted} calls initiated.${
          failedMsgs ? ` Errors: ${failedMsgs}` : ""
        }`
      );
      await loadDistributors();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Batch call failed");
    } finally {
      setCallingBatch(false);
    }
  };

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Distributor Directory & Morning Call List ({distributors.length})</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Priya calls distributors in Hindi/Hinglish/English daily for today&apos;s CB orders & generates post-call owner JSON reports
          </p>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            className="btn"
            disabled={callingBatch || distributors.length === 0}
            onClick={() => callBatch().catch(() => {})}
          >
            <PhoneCall size={15} />{" "}
            {callingBatch
              ? "Calling..."
              : selectedIds.length
              ? `Call Selected (${selectedIds.length})`
              : "Start Morning Calls (All)"}
          </button>
          <button className="btn btn-primary" onClick={openCreate}>
            <Plus size={15} /> Add Distributor
          </button>
        </div>
      </div>

      {status && !status.plivo.compliance.outbound_ready && (
        <div className="badge badge-warning" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          Live Plivo calling requires <code>PLIVO_AUTH_ID</code>, <code>PLIVO_AUTH_TOKEN</code>, approved <code>PLIVO_PHONE_NUMBER</code>, <code>GEMINI_API_KEY</code>, and <code>https://</code> <code>PUBLIC_BASE_URL</code>.
        </div>
      )}

      {feedback && (
        <div className="badge badge-success" style={{ marginBottom: 14, display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 14px", borderRadius: 8 }}>
          <span>{feedback}</span>
          <button className="btn btn-sm" onClick={onOpenCallTab}>
            View Live Calls & Reports
          </button>
        </div>
      )}

      {error && (
        <div className="badge badge-danger" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          {error}
        </div>
      )}

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th style={{ width: 32 }}>
                  <input
                    type="checkbox"
                    checked={distributors.length > 0 && selectedIds.length === distributors.length}
                    onChange={(e) =>
                      setSelectedIds(e.target.checked ? distributors.map((d) => d.id) : [])
                    }
                  />
                </th>
                <th>Distributor Name</th>
                <th>Phone</th>
                <th>City / Area</th>
                <th>Preferred Time</th>
                <th>Last Call Outcome</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {distributors.length ? (
                distributors.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(d.id)}
                        onChange={() => toggleSelect(d.id)}
                      />
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{d.name}</div>
                      {d.notes && (
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{d.notes}</div>
                      )}
                    </td>
                    <td className="tabular">{d.phone_number}</td>
                    <td>
                      {[d.city, d.area].filter(Boolean).join(", ") || "—"}
                    </td>
                    <td>{d.preferred_call_time || "09:30 AM"}</td>
                    <td>
                      {d.last_call_status ? (
                        <div>
                          <span className={statusBadge(d.last_call_status)}>
                            {d.last_call_status}
                          </span>
                          {d.last_called_at && (
                            <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 2 }}>
                              {new Date(d.last_called_at).toLocaleString()}
                            </div>
                          )}
                        </div>
                      ) : (
                        <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>Not called yet</span>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        {onOpenFreeDemo && (
                          <button
                            className="btn btn-sm btn-primary"
                            onClick={() =>
                              onOpenFreeDemo({
                                distributor_id: d.id,
                                distributor_name: d.name,
                                distributor_city: [d.city, d.area].filter(Boolean).join(", "),
                                phone_number: d.phone_number,
                              })
                            }
                          >
                            <Sparkles size={13} /> Free Demo
                          </button>
                        )}
                        <button
                          className="btn btn-sm"
                          disabled={callingSingleId === d.id}
                          onClick={() => callSingle(d).catch(() => {})}
                        >
                          <PhoneOutgoing size={13} />{" "}
                          {callingSingleId === d.id ? "Dialing..." : "Call (Plivo)"}
                        </button>
                        <button className="btn btn-sm" onClick={() => openEdit(d)}>
                          <Edit3 size={13} />
                        </button>
                        <button className="btn btn-sm" onClick={() => removeDistributor(d.id)}>
                          <Trash2 size={13} color="#b91c1c" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: 36, color: "var(--text-muted)" }}>
                    <Users size={24} style={{ opacity: 0.4, marginBottom: 6 }} />
                    <div>No distributors added yet. Click &quot;Add Distributor&quot; to build your morning calling list.</div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {modalOpen && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <h3 style={{ margin: 0 }}>{editing ? `Edit ${editing.name}` : "Add Distributor"}</h3>
              <button className="btn btn-sm" onClick={() => setModalOpen(false)}>
                <X size={15} />
              </button>
            </div>
            <form onSubmit={saveDistributor} style={{ display: "grid", gap: 12 }}>
              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Distributor Name</label>
                  <input
                    className="input"
                    placeholder="e.g. Sharma Traders"
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    required
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Mobile Number</label>
                  <input
                    className="input"
                    placeholder="+9198XXXXXXXX"
                    value={form.phone_number}
                    onChange={(e) => setForm({ ...form, phone_number: e.target.value })}
                    required
                  />
                </div>
              </div>
              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>City</label>
                  <input
                    className="input"
                    placeholder="e.g. Kanpur"
                    value={form.city}
                    onChange={(e) => setForm({ ...form, city: e.target.value })}
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Area / Territory</label>
                  <input
                    className="input"
                    placeholder="e.g. Kidwai Nagar"
                    value={form.area}
                    onChange={(e) => setForm({ ...form, area: e.target.value })}
                  />
                </div>
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Preferred Morning Call Time</label>
                <input
                  className="input"
                  value={form.preferred_call_time}
                  onChange={(e) => setForm({ ...form, preferred_call_time: e.target.value })}
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Notes for Priya</label>
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="Optional standing notes e.g. usually orders Milk Rusk 300gm & Suji Rusk"
                  value={form.notes}
                  onChange={(e) => setForm({ ...form, notes: e.target.value })}
                />
              </div>
              {error && <div className="badge badge-danger">{error}</div>}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="btn" onClick={() => setModalOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save Distributor
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
