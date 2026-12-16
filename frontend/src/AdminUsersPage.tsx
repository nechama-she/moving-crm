import { useEffect, useMemo, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import ResetPasswordButton from "./ResetPasswordButton";

type AppUser = {
  id: string;
  name: string;
  email: string;
  role: string;
  smartmoving_rep_id?: string;
  must_change_password?: boolean;
  companies?: { id: string; name: string }[];
};

type Company = {
  id: string;
  name: string;
};

export default function AdminUsersPage() {
  const { token, user } = useAuth();
  const canUse = user?.role === "admin";

  const [users, setUsers] = useState<AppUser[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [smartmovingRepId, setSmartmovingRepId] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [selectedCompanyIds, setSelectedCompanyIds] = useState<string[]>([]);
  const [showInitialCompanyPicker, setShowInitialCompanyPicker] = useState(false);

  const admins = useMemo(
    () => users.filter((u) => u.role === "admin").sort((a, b) => a.name.localeCompare(b.name)),
    [users]
  );

  useEffect(() => {
    if (!canUse) {
      setLoading(false);
      return;
    }
    void loadUsers();
  }, [token, canUse]);

  async function loadUsers() {
    setLoading(true);
    setError("");
    try {
      const [usersRes, companiesRes] = await Promise.all([
        fetch(`${API_BASE}/api/users`, { headers: authHeaders(token) }),
        fetch(`${API_BASE}/api/companies`, { headers: authHeaders(token) }),
      ]);
      if (!usersRes.ok) throw new Error(`Users HTTP ${usersRes.status}`);
      if (!companiesRes.ok) throw new Error(`Companies HTTP ${companiesRes.status}`);
      const userRows = (await usersRes.json()) as AppUser[];
      const companyRows = (await companiesRes.json()) as Company[];
      setUsers(userRows || []);
      setCompanies((companyRows || []).sort((a, b) => a.name.localeCompare(b.name)));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load users");
    } finally {
      setLoading(false);
    }
  }

  async function copyPassword() {
    if (!password) return;
    try {
      await navigator.clipboard.writeText(password);
      setInfo("Temporary password copied.");
    } catch {
      setError("Could not copy password. Please copy manually.");
    }
  }

  function toggleCompany(companyId: string) {
    setSelectedCompanyIds((prev) =>
      prev.includes(companyId) ? prev.filter((id) => id !== companyId) : [...prev, companyId]
    );
  }

  async function assignCompany(userId: string, companyId: string) {
    if (!companyId) return;
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/${userId}/companies`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ company_id: companyId }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to assign company" }));
        throw new Error(err.detail || "Failed to assign company");
      }
      setInfo("Company assigned.");
      await loadUsers();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to assign company");
    }
  }

  async function unassignCompany(userId: string, companyId: string) {
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/${userId}/companies/${companyId}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to remove company" }));
        throw new Error(err.detail || "Failed to remove company");
      }
      setInfo("Company removed.");
      await loadUsers();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to remove company");
    }
  }

  async function updateSmartmovingRepId(userId: string, smartmoving_rep_id: string) {
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/${userId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ smartmoving_rep_id: smartmoving_rep_id.trim() }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to update SmartMoving ID" }));
        throw new Error(err.detail || "Failed to update SmartMoving ID");
      }
      setInfo("SmartMoving ID updated.");
      await loadUsers();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update SmartMoving ID");
      throw err;
    }
  }

  async function createAdmin() {
    setError("");
    setInfo("");
    if (!name.trim() || !email.trim() || !password.trim()) {
      setError("Name, email, and password are required.");
      return;
    }

    setSaving(true);
    try {
      const res = await fetch(`${API_BASE}/api/users`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({
          name: name.trim(),
          email: email.trim(),
          password,
          role: "admin",
          smartmoving_rep_id: smartmovingRepId.trim(),
        }),
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to create admin" }));
        throw new Error(err.detail || "Failed to create admin");
      }

      const created = (await res.json()) as AppUser;

      for (const companyId of selectedCompanyIds) {
        const assignRes = await fetch(`${API_BASE}/api/users/${created.id}/companies`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders(token) },
          body: JSON.stringify({ company_id: companyId }),
        });
        if (!assignRes.ok) {
          const err = await assignRes.json().catch(() => ({ detail: "Company assignment failed" }));
          throw new Error(`Created admin but failed assigning company: ${err.detail || assignRes.status}`);
        }
      }

      setInfo("Admin user created.");
      setName("");
      setEmail("");
      setPassword("");
      setSmartmovingRepId("");
      setShowPassword(false);
      setSelectedCompanyIds([]);
      await loadUsers();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create admin");
    } finally {
      setSaving(false);
    }
  }

  if (!canUse) {
    return (
      <div style={{ padding: "20px 24px" }}>
        <h1 style={{ fontSize: 20, color: "#032d60", marginBottom: 8 }}>Admin Users</h1>
        <p style={{ color: "#ba0517" }}>Only admins can manage admin users.</p>
      </div>
    );
  }

  return (
    <div className="user-setup-page" style={{ padding: "20px 24px", overflow: "auto", height: "calc(100vh - 52px)", boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, marginBottom: 4 }}>Admin Users</h1>
      <p style={{ marginTop: 4, marginBottom: 16, color: "#706e6b" }}>
        Create admin users and optionally scope them to selected companies.
      </p>

      <div className="user-setup-create-card" style={{ border: "1px solid #dddbda", borderRadius: 4, padding: 16, background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)", marginBottom: 14 }}>
        <h2 style={sectionHeader}>Create Admin</h2>
        <div style={{ display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
          <label style={fieldLabel}>
            Name
            <input value={name} onChange={(e) => setName(e.target.value)} style={inputStyle} />
          </label>
          <label style={fieldLabel}>
            Email
            <input type="email" name="new-admin-email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} style={inputStyle} />
          </label>
          <label style={fieldLabel}>
            Temporary Password
            <div style={{ display: "grid", gap: 4 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  type={showPassword ? "text" : "password"}
                  name="new-admin-password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  style={{ ...inputStyle, flex: 1, height: 34 }}
                />
                <button className="slds-button"
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  style={{ border: "1px solid #dddbda", background: "#fff", borderRadius: 4, padding: "0 10px", fontSize: 12, height: 34 }}
                >
                  {showPassword ? "Hide" : "Show"}
                </button>
                <button className="slds-button"
                  type="button"
                  onClick={() => void copyPassword()}
                  disabled={!password}
                  style={{ border: "1px solid #dddbda", background: "#fff", borderRadius: 4, padding: "0 10px", fontSize: 12, height: 34 }}
                >
                  Copy
                </button>
              </div>
              <span style={{ display: "block", width: "100%", marginTop: 0, fontSize: 11, lineHeight: 1.35, color: "#706e6b", paddingLeft: 10 }}>
                Password must include uppercase, lowercase, and a number.
              </span>
            </div>
          </label>
          <label style={fieldLabel}>
            SmartMoving User ID
            <input value={smartmovingRepId} onChange={(e) => setSmartmovingRepId(e.target.value)} style={inputStyle} />
          </label>
        </div>

        <div style={{ marginTop: 12 }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: "#3e3e3c", marginBottom: 6 }}>Initial Company Scope (optional)</div>
          <div className="user-access-summary">
            <div>
              <strong>{selectedCompanyIds.length === 0 ? "All companies" : `${selectedCompanyIds.length} selected`}</strong>
              <span>{selectedCompanyIds.length === 0 ? "No company restrictions" : "Access limited to selected companies"}</span>
            </div>
            <button className="slds-button" type="button" onClick={() => setShowInitialCompanyPicker((open) => !open)}>
              {showInitialCompanyPicker ? "Done" : "Choose companies"}
            </button>
          </div>
          {showInitialCompanyPicker ? <div className="user-access-picker" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {companies.map((company) => {
              const checked = selectedCompanyIds.includes(company.id);
              return (
                <button className="slds-button"
                  type="button"
                  key={company.id}
                  onClick={() => toggleCompany(company.id)}
                  style={{
                    border: checked ? "1px solid #0176d3" : "1px solid #c9c7c5",
                    background: checked ? "#eaf5fe" : "#fff",
                    color: checked ? "#014486" : "#3e3e3c",
                    borderRadius: 16,
                    padding: "5px 10px",
                    fontSize: 12,
                  }}
                >
                  {company.name}
                </button>
              );
            })}
          </div> : null}
        </div>

        <div style={{ marginTop: 14 }}>
          <button className="slds-button"
            type="button"
            onClick={createAdmin}
            disabled={saving}
            style={{ border: "none", background: saving ? "#5a9fd4" : "#0176d3", color: "#fff", borderRadius: 4, padding: "8px 14px", fontWeight: 600 }}
          >
            {saving ? "Creating..." : "Create Admin"}
          </button>
        </div>
      </div>

      {error ? <p style={{ marginBottom: 10, color: "#ba0517", fontSize: 13 }}>{error}</p> : null}
      {info ? <p style={{ marginBottom: 10, color: "#2e844a", fontSize: 13 }}>{info}</p> : null}

      <div className="user-setup-list" style={{ border: "1px solid #dddbda", borderRadius: 4, overflow: "auto", background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)" }}>
        <table className="user-setup-table" style={{ width: "100%", borderCollapse: "collapse", minWidth: 980 }}>
          <thead>
            <tr>
              <th style={th}>Name</th>
              <th style={th}>Email</th>
              <th style={th}>Role</th>
              <th style={th}>SmartMoving User ID</th>
              <th style={th}>Companies</th>
              <th style={th}>Assign Company</th>
              <th style={th}>Password Reset Pending</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td style={td} colSpan={7}>Loading...</td>
              </tr>
            ) : null}
            {!loading && admins.length === 0 ? (
              <tr>
                <td style={td} colSpan={7}>No admin users yet.</td>
              </tr>
            ) : null}
            {!loading && admins.map((admin) => (
              <AdminRow
                key={admin.id}
                adminUser={admin}
                companies={companies}
                onUpdateSmartmovingId={updateSmartmovingRepId}
                onAssign={assignCompany}
                onUnassign={unassignCompany}
                onPasswordReset={() => setUsers((list) => list.map((row) => row.id === admin.id ? { ...row, must_change_password: true } : row))}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const sectionHeader: React.CSSProperties = {
  margin: "0 0 10px",
  fontSize: 13,
  fontWeight: 700,
  textTransform: "uppercase",
  letterSpacing: "0.05em",
  color: "#3e3e3c",
};

const fieldLabel: React.CSSProperties = {
  display: "grid",
  gap: 5,
  fontSize: 13,
  fontWeight: 600,
  color: "#3e3e3c",
};

const inputStyle: React.CSSProperties = {
  border: "1px solid #dddbda",
  borderRadius: 4,
  padding: "8px 10px",
  background: "#fff",
  fontSize: 13,
};

const th: React.CSSProperties = {
  padding: "9px 12px",
  textAlign: "left",
  fontSize: 11,
  fontWeight: 700,
  color: "#3e3e3c",
  borderBottom: "2px solid #dddbda",
  whiteSpace: "nowrap",
  background: "#f3f2f2",
  textTransform: "uppercase",
  letterSpacing: "0.04em",
};

const td: React.CSSProperties = {
  padding: "10px 12px",
  fontSize: 13,
  color: "#111827",
  verticalAlign: "top",
};

function AdminRow({
  adminUser,
  companies,
  onAssign,
  onUnassign,
  onUpdateSmartmovingId,
  onPasswordReset,
}: {
  adminUser: AppUser;
  companies: Company[];
  onAssign: (userId: string, companyId: string) => Promise<void>;
  onUnassign: (userId: string, companyId: string) => Promise<void>;
  onUpdateSmartmovingId: (userId: string, smartmovingRepId: string) => Promise<void>;
  // A new temporary password was set: they must choose their own at their next login.
  onPasswordReset: () => void;
}) {
  const [selectedCompanyId, setSelectedCompanyId] = useState("");
  const [showCompanyManager, setShowCompanyManager] = useState(false);
  const [smartmovingRepId, setSmartmovingRepId] = useState(adminUser.smartmoving_rep_id || "");
  const [savingSmartmovingId, setSavingSmartmovingId] = useState(false);
  const assigned = adminUser.companies || [];
  const assignedIds = new Set(assigned.map((c) => c.id));
  const availableCompanies = companies.filter((c) => !assignedIds.has(c.id));

  useEffect(() => {
    setSmartmovingRepId(adminUser.smartmoving_rep_id || "");
  }, [adminUser.smartmoving_rep_id]);

  return (
    <tr className="user-setup-record" style={{ borderTop: "1px solid #e5e7eb" }}>
      <td data-label="Name" style={td}>{adminUser.name}</td>
      <td data-label="Email" style={td}>{adminUser.email}</td>
      <td data-label="Role" style={td}>{adminUser.role}</td>
      <td data-label="SmartMoving User ID" style={td}>
        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <input
            value={smartmovingRepId}
            onChange={(e) => setSmartmovingRepId(e.target.value)}
            style={{ ...inputStyle, minWidth: 180, padding: "6px 8px" }}
          />
          <button className="slds-button"
            type="button"
            disabled={savingSmartmovingId || smartmovingRepId.trim() === (adminUser.smartmoving_rep_id || "").trim()}
            onClick={async () => {
              setSavingSmartmovingId(true);
              try {
                await onUpdateSmartmovingId(adminUser.id, smartmovingRepId);
              } catch {
                // The parent displays the API error.
              } finally {
                setSavingSmartmovingId(false);
              }
            }}
            style={{ border: "1px solid #0176d3", background: "#fff", color: "#0176d3", borderRadius: 4, padding: "6px 9px", fontSize: 12, fontWeight: 600 }}
          >
            {savingSmartmovingId ? "Saving..." : "Save"}
          </button>
        </div>
      </td>
      <td data-label="Companies" style={td}>
        <div className="user-access-summary">
          <div>
            <strong>{assigned.length === 0 ? "All companies" : `${assigned.length} companies`}</strong>
            <span>{assigned.length === 0 ? "No restrictions" : assigned.slice(0, 2).map((company) => company.name).join(", ")}{assigned.length > 2 ? ` +${assigned.length - 2}` : ""}</span>
          </div>
          <button className="slds-button" type="button" onClick={() => setShowCompanyManager((open) => !open)}>
            {showCompanyManager ? "Done" : "Manage access"}
          </button>
        </div>
        {showCompanyManager ? <div className="user-access-picker" style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          {assigned.map((c) => (
            <span key={c.id} style={{ display: "inline-flex", alignItems: "center", gap: 6, border: "1px solid #c9c7c5", borderRadius: 16, padding: "3px 8px", fontSize: 12, color: "#3e3e3c", background: "#f8f9fa" }}>
              {c.name}
              <button className="slds-button"
                type="button"
                onClick={() => void onUnassign(adminUser.id, c.id)}
                style={{ border: "none", background: "transparent", color: "#ba0517", fontSize: 12, padding: 0, cursor: "pointer" }}
                title="Remove"
              >
                x
              </button>
            </span>
          ))}
        </div> : null}
      </td>
      <td className={showCompanyManager ? "" : "user-access-assign-collapsed"} data-label="Assign Company" style={td}>
        {showCompanyManager ? <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <select value={selectedCompanyId} onChange={(e) => setSelectedCompanyId(e.target.value)} style={{ ...inputStyle, minWidth: 220 }}>
            <option value="">Select company...</option>
            {availableCompanies.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <button className="slds-button"
            type="button"
            onClick={() => void onAssign(adminUser.id, selectedCompanyId)}
            disabled={!selectedCompanyId}
            style={{ border: "1px solid #0176d3", background: "#fff", color: "#0176d3", borderRadius: 4, padding: "6px 10px", fontSize: 12, fontWeight: 600 }}
          >
            Assign
          </button>
        </div> : <span style={{ color: "#706e6b", fontSize: 12 }}>Use Manage access</span>}
      </td>
      <td data-label="Password Reset Pending" style={td}>{adminUser.must_change_password ? "Yes" : "No"}
        <ResetPasswordButton userId={adminUser.id} userName={adminUser.name} onReset={onPasswordReset} /></td>
    </tr>
  );
}
