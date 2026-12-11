import CompanyLogoEditor from './CompanyLogoEditor';
import ToggleSwitch from './ToggleSwitch';
import BrokerRoutesCard, { type BrokerRoute } from './BrokerRoutesCard';
import "./CompaniesPage.css";
import { useEffect, useMemo, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";

type Company = {
  id: string;
  name: string;
  color?: string;
  logo?: string;
  phone?: string;
  office_address?: string;
  dot_number?: string;
  mc_number?: string;
  website?: string;
  valuation_per_lb?: number | null;
  sender_email?: string;
  facebook_page_id?: string;
  aircall_number_id?: string;
  aircall_name?: string;
  dispatches_for_company_id?: string;
  samrtmoving_branch_id?: string;
  granot_api_id?: string;
  granot_mover_ref?: string;
  timezone?: string;
  is_default_company?: boolean;
  company_type?: string;
  // Off: the chat does not answer the Messenger and Instagram messages to the company's page.
  messenger_chat_enabled?: boolean;
  mail_provider?: string;
  gmail_client_id?: string;
  has_gmail_client_secret?: boolean;
  gmail_connected?: boolean;
  gmail_pubsub_topic?: string;
  // Admins: the address the company's Pub/Sub push subscription calls.
  gmail_push_path?: string;
};

type CompanyForm = {
  name: string;
  color: string;
  logo: string;
  phone: string;
  office_address: string;
  dot_number: string;
  mc_number: string;
  website: string;
  valuation_per_lb: string;
  sender_email: string;
  facebook_page_id: string;
  aircall_number_id: string;
  aircall_name: string;
  dispatches_for_company_id: string;
  samrtmoving_branch_id: string;
  granot_api_id: string;
  granot_mover_ref: string;
  timezone: string;
  company_type: string;
  mail_provider: string;
  gmail_client_id: string;
  // Typed to save a new one; the saved one is never shown.
  gmail_client_secret: string;
  has_gmail_client_secret: boolean;
  gmail_pubsub_topic: string;
};

const emptyForm: CompanyForm = {
  name: "",
  color: "",
  logo: "",
  phone: "",
  office_address: "",
  dot_number: "",
  mc_number: "",
  website: "",
  valuation_per_lb: "",
  sender_email: "",
  facebook_page_id: "",
  aircall_number_id: "",
  aircall_name: "",
  dispatches_for_company_id: "",
  samrtmoving_branch_id: "",
  granot_api_id: "",
  granot_mover_ref: "",
  timezone: "America/New_York",
  company_type: "mover",
  mail_provider: "",
  gmail_client_id: "",
  gmail_client_secret: "",
  has_gmail_client_secret: false,
  gmail_pubsub_topic: "",
};

export default function CompaniesPage() {
  const { token, user } = useAuth();
  const canUse = user?.role === "admin";

  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingDefault, setSavingDefault] = useState(false);
  // The company whose chat switch is being saved.
  const [savingChatId, setSavingChatId] = useState("");
  const [error, setError] = useState("");
  // Back from Connect Gmail: Google's answer, as the CRM read it.
  const [info, setInfo] = useState(() => {
    const result = new URLSearchParams(window.location.search).get("gmail");
    return result === "connected" ? "Gmail connected." : result === "failed" ? "Gmail did not connect. Check the Google codes and try again."
      : result === "nomail" ? "Gmail connected for sending, but new mail is not coming in: check the Pub/Sub topic and click Connect Gmail again."
      : result === "cancelled" ? "Gmail was not connected." : "";
  });

  const [form, setForm] = useState<CompanyForm>(emptyForm);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  // The form opens in a panel beside the list, for a new company or the one being edited.
  const [sheetOpen, setSheetOpen] = useState(false);
  // The broker's areas, loaded when a broker opens in the form, and saved with it.
  const [routes, setRoutes] = useState<BrokerRoute[]>([]);
  const [routesLoading, setRoutesLoading] = useState(false);

  const editing = !!editingId;
  const previewColor = form.color || generateCompanyColor(form.name || "Company");

  useEffect(() => {
    if (!canUse) {
      setLoading(false);
      return;
    }
    void loadCompanies();
  }, [token, canUse]);

  async function loadCompanies() {
    setLoading(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/companies`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as Company[];
      setCompanies((data || []).sort((a, b) => (a.name || "").localeCompare(b.name || "")));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load companies");
    } finally {
      setLoading(false);
    }
  }

  function updateField<K extends keyof CompanyForm>(key: K, value: CompanyForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  function resetForm() {
    setEditingId(null);
    setForm(emptyForm);
    setRoutes([]);
  }

  async function loadRoutes(companyId: string) {
    setRoutesLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/companies/${companyId}/broker-routes`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Could not load the broker's areas (HTTP ${res.status})`);
      setRoutes(await res.json() as BrokerRoute[]);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not load the broker's areas");
    } finally {
      setRoutesLoading(false);
    }
  }

  function startEdit(company: Company) {
    setEditingId(company.id);
    setForm({
      name: company.name || "",
      color: company.color || "",
      logo: company.logo || "",
      phone: company.phone || "",
      office_address: company.office_address || "",
      dot_number: company.dot_number || "",
      mc_number: company.mc_number || "",
      website: company.website || "",
      valuation_per_lb: company.valuation_per_lb == null ? "" : String(company.valuation_per_lb),
      sender_email: company.sender_email || "",
      facebook_page_id: company.facebook_page_id || "",
      aircall_number_id: company.aircall_number_id || "",
      aircall_name: company.aircall_name || "",
      dispatches_for_company_id: company.dispatches_for_company_id || "",
      samrtmoving_branch_id: company.samrtmoving_branch_id || "",
      granot_api_id: company.granot_api_id || "",
      granot_mover_ref: company.granot_mover_ref || "",
      timezone: company.timezone || "America/New_York",
      company_type: company.company_type || "mover",
      mail_provider: company.mail_provider || "",
      gmail_client_id: company.gmail_client_id || "",
      gmail_client_secret: "",
      has_gmail_client_secret: !!company.has_gmail_client_secret,
      gmail_pubsub_topic: company.gmail_pubsub_topic || "",
    });
    setRoutes([]);
    setError("");
    setInfo("");
    if (company.company_type === "broker") void loadRoutes(company.id);
  }

  async function saveCompany() {
    setError("");
    setInfo("");

    if (!form.name.trim()) {
      setError("Company name is required.");
      return;
    }

    setSaving(true);
    try {
      const payload = {
        name: form.name.trim(),
        color: form.color.trim(),
        logo: form.logo,
        phone: form.phone.trim(),
        office_address: form.office_address.trim(),
        dot_number: form.dot_number.trim(),
        mc_number: form.mc_number.trim(),
        website: form.website.trim(),
        valuation_per_lb: form.valuation_per_lb.trim() === "" ? null : Number(form.valuation_per_lb),
        sender_email: form.sender_email.trim(),
        facebook_page_id: form.facebook_page_id.trim(),
        aircall_number_id: form.aircall_number_id.trim(),
        aircall_name: form.aircall_name.trim(),
        dispatches_for_company_id: form.dispatches_for_company_id || null,
        samrtmoving_branch_id: form.samrtmoving_branch_id.trim(),
        granot_api_id: form.granot_api_id.trim(),
        granot_mover_ref: form.granot_mover_ref.trim(),
        timezone: form.timezone.trim() || "America/New_York",
        company_type: form.company_type,
        mail_provider: form.mail_provider,
        gmail_client_id: form.gmail_client_id.trim(),
        gmail_client_secret: form.gmail_client_secret.trim(),
        gmail_pubsub_topic: form.gmail_pubsub_topic.trim(),
      };

      const url = editingId ? `${API_BASE}/api/companies/${editingId}` : `${API_BASE}/api/companies`;
      const method = editingId ? "PUT" : "POST";

      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      if (form.company_type === "broker") {
        const saved = await res.json() as Company;
        // The company is saved first: a new broker gets its id, and a mover becoming a broker its type.
        setEditingId(saved.id);
        const routesRes = await fetch(`${API_BASE}/api/companies/${saved.id}/broker-routes`, {
          method: "PUT",
          headers: { "Content-Type": "application/json", ...authHeaders(token) },
          body: JSON.stringify({ routes: routes.map(route => ({ ...route, areas: route.areas.map(area => ({ state: area.state, zip_codes: area.zip_codes.map(zip => zip.trim()).filter(Boolean) })) })) }),
        });
        if (!routesRes.ok) {
          const err = await routesRes.json().catch(() => ({}));
          await loadCompanies();
          throw new Error(typeof err.detail === "string" ? err.detail : "Company saved, but its areas were not: each area needs a state and at least one mover.");
        }
        setRoutes(await routesRes.json() as BrokerRoute[]);
      }

      setInfo(editing ? "Company updated." : "Company created.");
      resetForm();
      setSheetOpen(false);
      await loadCompanies();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to save company");
    } finally {
      setSaving(false);
    }
  }

  // Connect Gmail: to Google's sign-in for the company's mailbox; Google brings the browser back here.
  async function connectGmail(companyId: string) {
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/companies/${companyId}/gmail/connect?origin=${encodeURIComponent(window.location.origin)}`, { headers: authHeaders(token) });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
      window.location.assign(data.url);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not connect Gmail");
    }
  }

  async function setDefaultCompany(company: Company, checked: boolean) {
    setSavingDefault(true);
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/companies/${company.id}/default`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ is_default_company: checked }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || "Failed to update default company");
      }
      setCompanies(await res.json() as Company[]);
      setInfo(checked ? `${company.name} is now the default company.` : "Default company cleared.");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update default company");
    } finally {
      setSavingDefault(false);
    }
  }

  async function setCompanyChat(company: Company, enabled: boolean) {
    setSavingChatId(company.id);
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/companies/${company.id}/messenger-chat`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ enabled }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || "Failed to update the chat");
      }
      const saved = await res.json() as Pick<Company, "messenger_chat_enabled">;
      setCompanies(previous => previous.map(c => c.id === company.id ? { ...c, messenger_chat_enabled: saved.messenger_chat_enabled } : c));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update the chat");
    } finally {
      setSavingChatId("");
    }
  }

  async function deleteCompany(company: Company) {
    const ok = window.confirm(`Delete company ${company.name}? This cannot be undone.`);
    if (!ok) return;

    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/companies/${company.id}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || "Failed to delete company");
      }
      setInfo("Company deleted.");
      if (editingId === company.id) resetForm();
      await loadCompanies();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete company");
    }
  }

  const filteredCompanies = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return companies;
    return companies.filter((c) => {
      const fields = [
        c.name || "",
        c.color || "",
        c.phone || "",
        c.office_address || "",
        c.dot_number || "",
        c.sender_email || "",
        c.facebook_page_id || "",
        c.aircall_number_id || "",
        c.aircall_name || "",
        c.samrtmoving_branch_id || "",
        c.granot_api_id || "",
        c.granot_mover_ref || "",
        c.timezone || "",
      ];
      return fields.some((v) => v.toLowerCase().includes(q));
    });
  }, [companies, search]);

  const companyName = (id?: string) => companies.find((c) => c.id === id)?.name || "";

  function openNew() {
    resetForm();
    setSheetOpen(true);
    setError("");
    setInfo("");
  }

  function closeSheet() {
    if (saving) return;
    resetForm();
    setSheetOpen(false);
  }

  if (!canUse) {
    return (
      <div className="companies-page">
        <div className="companies-head"><div><h1>Companies</h1><p>Only admins can manage company settings.</p></div></div>
      </div>
    );
  }

  return (
    <div className="companies-page">
      <div className="companies-head">
        <div>
          <h1>Companies</h1>
          <p>Company records used for lead routing, messaging, paperwork and integrations.</p>
        </div>
        <div className="companies-tools">
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search companies" aria-label="Search companies" />
          <button className="companies-btn is-primary" type="button" onClick={openNew}>
            <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>
            New company
          </button>
        </div>
      </div>

      {!sheetOpen && error ? <p className="companies-message is-error" role="alert">{error}</p> : null}
      {info ? <p className="companies-message is-info" role="status">{info}</p> : null}

      {loading ? <p className="companies-empty">Loading...</p> : null}
      {!loading && filteredCompanies.length === 0 ? <p className="companies-empty">No companies found.</p> : null}

      <div className="companies-grid">
        {!loading && filteredCompanies.map((company) => {
          const color = company.color || generateCompanyColor(company.name || "Company");
          return (
            <article key={company.id} className={`company-card${editingId === company.id ? " is-editing" : ""}`}>
              <div className="company-card-head">
                <span className="company-avatar" style={{ background: color }}>
                  {company.logo ? <img src={company.logo} alt="" /> : initials(company.name)}
                </span>
                <div className="company-card-title">
                  <h2>{company.name || "-"}</h2>
                  <span>{company.company_type === "broker" ? "Broker" : company.dispatches_for_company_id ? `Subcontractor for ${companyName(company.dispatches_for_company_id) || "another company"}` : "Own contracts"}</span>
                </div>
              </div>
              <label className="company-default" title="SMS sender for customer verification when no company is assigned">
                <input
                  type="checkbox"
                  aria-label={`Use ${company.name} as default company`}
                  checked={!!company.is_default_company}
                  disabled={savingDefault || saving}
                  onChange={(e) => void setDefaultCompany(company, e.target.checked)}
                />
                Default company
              </label>
              <ToggleSwitch checked={company.messenger_chat_enabled !== false} disabled={savingChatId === company.id || saving}
                onChange={enabled => void setCompanyChat(company, enabled)}
                label={company.messenger_chat_enabled !== false ? "Chat on" : "Chat off"}
                title="Off: the chat does not answer the Messenger and Instagram messages to this company's page." />
              <dl className="company-facts">
                <Fact label="Phone" value={company.phone} />
                <Fact label="Office" value={company.office_address} />
                <Fact label="Website" value={company.website} />
                <Fact label="Timezone" value={company.timezone} />
              </dl>
              <div className="company-card-section">
                <h3>Integrations</h3>
                <dl className="company-facts">
                  <Fact label="Company ID" value={company.id} id />
                  <Fact label="Facebook Page" value={company.facebook_page_id} id />
                  <Fact label="Aircall" value={[company.aircall_name, company.aircall_number_id].filter(Boolean).join(" - ")} />
                  <Fact label="SmartMoving" value={company.samrtmoving_branch_id} id />
                  <Fact label="Granot" value={[company.granot_api_id, company.granot_mover_ref].filter(Boolean).join(" - ")} />
                </dl>
              </div>
              <div className="company-card-actions">
                <button className="companies-btn is-small" type="button" onClick={() => { startEdit(company); setSheetOpen(true); }}>Edit</button>
                <button className="companies-btn is-small is-danger" type="button" onClick={() => void deleteCompany(company)}>Delete</button>
              </div>
            </article>
          );
        })}
      </div>

      {sheetOpen ? <>
        <div className="companies-scrim" onClick={closeSheet} />
        <div className="companies-sheet" role="dialog" aria-modal="true" aria-labelledby="companies-sheet-title"
          onKeyDown={(e) => { if (e.key === "Escape") closeSheet(); }}>
          <div className="companies-sheet-head">
            <h2 id="companies-sheet-title">{editing ? `Edit ${form.name || "company"}` : "New company"}</h2>
            <button className="companies-btn is-small" type="button" onClick={closeSheet} disabled={saving} aria-label="Close">
              <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M6 6l12 12M18 6 6 18" /></svg>
            </button>
          </div>
          <form className="companies-sheet-body" id="company-form" onSubmit={(e) => { e.preventDefault(); void saveCompany(); }}>
            <fieldset className="companies-fieldset">
              <legend>Company</legend>
              <CompanyLogoEditor key={editingId || "new"} value={form.logo} name={form.name} color={previewColor} disabled={saving} onChange={value => updateField("logo", value)} />
              <div className="companies-fields">
                <label className="companies-field">
                  Name
                  <input value={form.name} onChange={(e) => updateField("name", e.target.value)} autoFocus required />
                </label>
                <label className="companies-field">
                  Color
                  <span className="companies-color">
                    <input type="color" value={previewColor} onChange={(e) => updateField("color", e.target.value)} aria-label="Pick color" />
                    <input value={form.color} onChange={(e) => updateField("color", e.target.value)} placeholder="Auto-generated if blank" />
                  </span>
                </label>
                <label className="companies-field">
                  Type
                  <select value={form.company_type} onChange={(e) => updateField("company_type", e.target.value)}>
                    <option value="mover">Mover</option>
                    <option value="broker">Broker</option>
                  </select>
                  <small>A broker only quotes: its leads go to the movers set for each area.</small>
                </label>
                <label className="companies-field">
                  Phone
                  <input type="tel" value={form.phone} onChange={(e) => updateField("phone", e.target.value)} />
                </label>
                <label className="companies-field">
                  Timezone
                  <input value={form.timezone} onChange={(e) => updateField("timezone", e.target.value)} />
                </label>
                <label className="companies-field is-wide">
                  Website
                  <input value={form.website} onChange={(e) => updateField("website", e.target.value)} inputMode="url" placeholder="https://www.company.com" maxLength={255} />
                  <small>Used in message templates (@CompanyWebsite).</small>
                </label>
              </div>
            </fieldset>

            {form.company_type === "broker" ? <fieldset className="companies-fieldset">
              <legend>Movers by area</legend>
              {routesLoading ? <p className="broker-routes-empty">Loading...</p>
                : <BrokerRoutesCard routes={routes} disabled={saving}
                  movers={companies.filter((c) => c.id !== editingId && c.company_type !== "broker").map((c) => ({ id: c.id, name: c.name }))}
                  onChange={setRoutes} />}
            </fieldset> : null}

            <fieldset className="companies-fieldset">
              <legend>Paperwork</legend>
              <div className="companies-fields">
                <label className="companies-field">
                  USDOT number
                  <input value={form.dot_number} onChange={(e) => updateField("dot_number", e.target.value)} inputMode="numeric" placeholder="Enter USDOT number" maxLength={30} />
                </label>
                <label className="companies-field">
                  ICC/MC number
                  <input value={form.mc_number} onChange={(e) => updateField("mc_number", e.target.value)} placeholder="Enter MC number" maxLength={30} />
                  <small>Printed on the Bill of Lading.</small>
                </label>
                <label className="companies-field">
                  Valuation ($ per lb)
                  <input type="number" min={0} step="0.01" value={form.valuation_per_lb} onChange={(e) => updateField("valuation_per_lb", e.target.value)} placeholder="e.g. 0.60" />
                  <small>Printed on work orders.</small>
                </label>
              </div>
            </fieldset>

            <fieldset className="companies-fieldset">
              <legend>Office and email</legend>
              <div className="companies-fields">
                <label className="companies-field is-wide">
                  Office address
                  <input value={form.office_address} onChange={(e) => updateField("office_address", e.target.value)} placeholder="Street address, city, state, ZIP" maxLength={1000} />
                  <small>Used for local travel time: office to pickup, and delivery back to office.</small>
                </label>
                <label className="companies-field is-wide">
                  Sender email
                  <input type="email" value={form.sender_email} onChange={(e) => updateField("sender_email", e.target.value)} placeholder="sales@company.com" maxLength={255} />
                  <small>Customer emails (verification codes) are sent from this address. Its domain must be verified in AWS SES first; leave empty to use the generic AWS sender.</small>
                </label>
                <label className="companies-field is-wide">
                  Mailbox
                  <select value={form.mail_provider} onChange={(e) => updateField("mail_provider", e.target.value)}>
                    <option value="">Other (send through Amazon SES)</option>
                    <option value="google">Google (send through Gmail)</option>
                  </select>
                  <small>Google: the CRM's emails to customers go out from this Gmail and show in its Sent folder.</small>
                </label>
                {form.mail_provider === "google" ? <>
                  <label className="companies-field">
                    Google Client ID
                    <input value={form.gmail_client_id} onChange={(e) => updateField("gmail_client_id", e.target.value)} maxLength={255} autoComplete="off" />
                  </label>
                  <label className="companies-field">
                    Google Client secret
                    <input type="password" value={form.gmail_client_secret} onChange={(e) => updateField("gmail_client_secret", e.target.value)} maxLength={255} autoComplete="new-password"
                      placeholder={form.has_gmail_client_secret ? "Saved. Type a new one to replace it." : ""} />
                  </label>
                  <label className="companies-field is-wide">
                    Google Pub/Sub topic
                    <input value={form.gmail_pubsub_topic} onChange={(e) => updateField("gmail_pubsub_topic", e.target.value)} maxLength={255} placeholder="projects/moving-crm-516622/topics/gmail" />
                    <small>Where Gmail tells the CRM about new mail.</small>
                  </label>
                  {companies.find((c) => c.id === editingId)?.gmail_push_path ? (
                    <label className="companies-field is-wide">
                      Push address (for the Pub/Sub subscription)
                      <input readOnly value={window.location.origin + companies.find((c) => c.id === editingId)!.gmail_push_path} onFocus={(e) => e.currentTarget.select()} />
                    </label>
                  ) : null}
                  <div className="companies-field is-wide">
                    {(() => {
                      const saved = companies.find((c) => c.id === editingId);
                      const ready = !!saved && saved.mail_provider === "google" && !!saved.gmail_client_id && !!saved.has_gmail_client_secret;
                      return <>
                        <span>{saved?.gmail_connected ? "Gmail connected" : "Gmail not connected"}</span>
                        <button className="companies-btn" type="button" disabled={!ready || saving} onClick={() => void connectGmail(saved!.id)}>
                          {saved?.gmail_connected ? "Connect Gmail again" : "Connect Gmail"}
                        </button>
                        <small>{ready ? "Sign in with the sender email's Google account and click Allow." : "Save the company with the Google codes first."}</small>
                      </>;
                    })()}
                  </div>
                </> : null}
              </div>
            </fieldset>

            <fieldset className="companies-fieldset">
              <legend>Integrations</legend>
              <div className="companies-fields">
                <label className="companies-field">
                  Facebook Page ID
                  <input value={form.facebook_page_id} onChange={(e) => updateField("facebook_page_id", e.target.value)} />
                </label>
                <label className="companies-field">
                  Aircall Number ID
                  <input value={form.aircall_number_id} onChange={(e) => updateField("aircall_number_id", e.target.value)} />
                </label>
                <label className="companies-field">
                  Aircall Name
                  <input value={form.aircall_name} onChange={(e) => updateField("aircall_name", e.target.value)} placeholder="e.g. Gorilla New Jersey" />
                </label>
                <label className="companies-field">
                  SmartMoving Branch ID
                  <input value={form.samrtmoving_branch_id} onChange={(e) => updateField("samrtmoving_branch_id", e.target.value)} />
                </label>
                <label className="companies-field">
                  Granot API ID
                  <input value={form.granot_api_id} onChange={(e) => updateField("granot_api_id", e.target.value)} />
                </label>
                <label className="companies-field">
                  Granot Mover Ref
                  <input value={form.granot_mover_ref} onChange={(e) => updateField("granot_mover_ref", e.target.value)} />
                </label>
              </div>
            </fieldset>

            <fieldset className="companies-fieldset">
              <legend>Contracts</legend>
              <div className="companies-fields">
                <label className="companies-field is-wide">
                  Subcontractor for (contract company)
                  <select value={form.dispatches_for_company_id} onChange={(e) => updateField("dispatches_for_company_id", e.target.value)}>
                    <option value="">Own contracts</option>
                    {companies.filter((c) => c.id !== editingId && !c.dispatches_for_company_id).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                  <small>When SmartMoving sends this company, use the selected company for the contract and this company as the subcontractor. Existing subcontractor assignments are kept.</small>
                </label>
              </div>
            </fieldset>
          </form>
          <div className="companies-sheet-foot">
            {error ? <p className="companies-message is-error" role="alert">{error}</p> : null}
            <button className="companies-btn" type="button" onClick={closeSheet} disabled={saving}>Cancel</button>
            <button className="companies-btn is-primary" type="submit" form="company-form" disabled={saving}>
              {saving ? (editing ? "Saving..." : "Creating...") : (editing ? "Save company" : "Create company")}
            </button>
          </div>
        </div>
      </> : null}
    </div>
  );
}

// A company detail on its card: the value, or a muted dash when it is not set; an id selects whole on a click.
function Fact({ label, value, id }: { label: string; value?: string; id?: boolean }) {
  return <>
    <dt>{label}</dt>
    <dd className={!value ? "is-empty" : id ? "is-id" : undefined}>{value || "-"}</dd>
  </>;
}

function initials(name?: string) {
  return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((word) => word[0].toUpperCase()).join("");
}

function generateCompanyColor(name: string): string {
  const normalizedName = (name || "company").trim().toLowerCase() || "company";
  const digest = sha1Bytes(normalizedName);
  const hue = ((digest[0] << 8) | digest[1]) % 360;
  const saturation = 58 + (digest[2] % 15);
  const lightness = 42 + (digest[3] % 12);
  return hslToHex(hue, saturation / 100, lightness / 100);
}

function sha1Bytes(value: string): Uint8Array {
  let hash = 2166136261;
  for (let idx = 0; idx < value.length; idx += 1) {
    hash ^= value.charCodeAt(idx);
    hash = Math.imul(hash, 16777619);
  }

  const out = new Uint8Array(4);
  out[0] = (hash >>> 24) & 0xff;
  out[1] = (hash >>> 16) & 0xff;
  out[2] = (hash >>> 8) & 0xff;
  out[3] = hash & 0xff;
  return out;
}

function hslToHex(hue: number, saturation: number, lightness: number): string {
  const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation;
  const hueSection = hue / 60;
  const xVal = chroma * (1 - Math.abs((hueSection % 2) - 1));

  let red1 = 0;
  let green1 = 0;
  let blue1 = 0;

  if (hueSection >= 0 && hueSection < 1) {
    red1 = chroma;
    green1 = xVal;
  } else if (hueSection < 2) {
    red1 = xVal;
    green1 = chroma;
  } else if (hueSection < 3) {
    green1 = chroma;
    blue1 = xVal;
  } else if (hueSection < 4) {
    green1 = xVal;
    blue1 = chroma;
  } else if (hueSection < 5) {
    red1 = xVal;
    blue1 = chroma;
  } else {
    red1 = chroma;
    blue1 = xVal;
  }

  const match = lightness - chroma / 2;
  const red = Math.round((red1 + match) * 255);
  const green = Math.round((green1 + match) * 255);
  const blue = Math.round((blue1 + match) * 255);

  return `#${red.toString(16).padStart(2, "0")}${green.toString(16).padStart(2, "0")}${blue.toString(16).padStart(2, "0")}`;
}
