import React, { useState } from "react";
import { PhoneCall, ShieldCheck } from "lucide-react";
import { apiRequest, setToken } from "../api/client";

interface Props {
  onLoggedIn: (username: string) => void;
}

export const LoginPage: React.FC<Props> = ({ onLoggedIn }) => {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await apiRequest<{ access_token: string; username: string }>(
        "/api/auth/login",
        {
          method: "POST",
          body: JSON.stringify({ username, password }),
        }
      );
      setToken(res.access_token);
      onLoggedIn(res.username);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "grid",
        placeItems: "center",
        padding: 20,
        background: "linear-gradient(155deg, #0f172a 0%, #134e4a 60%, #1e293b 100%)",
      }}
    >
      <div className="card card-pad" style={{ maxWidth: 420, width: "100%", padding: 32 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 20 }}>
          <div className="brand-mark">
            <PhoneCall size={20} />
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: 18, lineHeight: 1.25 }}>Shree DM Electric Company</h1>
            <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
              AI Phone Customer Care Console
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmit}>
          <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
            Admin Username
          </label>
          <input
            className="input"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            style={{ marginBottom: 14 }}
          />

          <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
            Password
          </label>
          <input
            className="input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Enter admin password"
            required
            style={{ marginBottom: 18 }}
          />

          {error && (
            <div
              className="badge badge-danger"
              style={{ width: "100%", borderRadius: 8, padding: "9px 12px", marginBottom: 14 }}
            >
              {error}
            </div>
          )}

          <button
            className="btn btn-primary"
            type="submit"
            disabled={loading}
            style={{ width: "100%", padding: "10px 16px" }}
          >
            <ShieldCheck size={16} />
            {loading ? "Signing in..." : "Sign in to Console"}
          </button>
        </form>

        <div
          style={{
            marginTop: 18,
            paddingTop: 14,
            borderTop: "1px solid var(--border)",
            fontSize: 12.5,
            color: "var(--text-muted)",
          }}
        >
          Default dev credentials configured via <code>.env</code> (<code>ADMIN_USERNAME</code> /{" "}
          <code>ADMIN_PASSWORD</code>).
        </div>
      </div>
    </div>
  );
};
