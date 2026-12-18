import { BrowserRouter, Routes, Route, Navigate, useLocation, NavLink } from "react-router-dom";
import { lazy, Suspense, useEffect, useState } from "react";
import MainNavigation from "./MainNavigation";
import { pageName, setPageTitle } from "./pageTitle";
import { AuthProvider, useAuth } from "./AuthContext";
import ErrorBoundary from "./ErrorBoundary";
import GlobalLeadSearch from "./GlobalLeadSearch";
import CustomerActivityNotice from "./CustomerActivityNotice";
import { getUiMode, onUiModeChange, setUiMode } from "./aurora/uiMode";

const CustomerMovePage = lazy(() => import("./CustomerMovePage"));
const LiveSwitchCallbackPage = lazy(() => import("./LiveSwitchCallbackPage"));
const WalkthroughRequestsPage = lazy(() => import("./WalkthroughRequestsPage"));
import LoginPage from "./LoginPage";
const ChangePasswordPage = lazy(() => import("./ChangePasswordPage"));
const LeadsList = lazy(() => import("./LeadsList"));
const AuroraShell = lazy(() => import("./aurora/AuroraShell"));
const AuroraLeads = lazy(() => import("./aurora/AuroraLeads"));
const AuroraLogin = lazy(() => import("./aurora/AuroraLogin"));
const AuroraInbox = lazy(() => import("./aurora/AuroraInbox"));
const AuroraSettings = lazy(() => import("./aurora/AuroraSettings"));
const LeadDetail = lazy(() => import("./LeadDetail"));
const OutreachEventsPage = lazy(() => import("./OutreachEventsPage"));
const PeriodAssignPage = lazy(() => import("./PeriodAssignPage"));
const SalesRepsPage = lazy(() => import("./SalesRepsPage"));
const DispatchPage = lazy(() => import("./DispatchPage"));
const LongDistanceTripsPage = lazy(() => import("./LongDistanceTripsPage"));
const CompaniesPage = lazy(() => import("./CompaniesPage"));
const CompanyTemplatesPage = lazy(() => import("./CompanyTemplatesPage"));
const MessageTemplatesPage = lazy(() => import("./MessageTemplatesPage"));
const InventoryCatalogPage = lazy(() => import("./InventoryCatalogPage"));
const MovingTermsPage = lazy(() => import("./MovingTermsPage"));
const SettingsPage = lazy(() => import("./SettingsPage"));
const CompanyDocumentsPage = lazy(() => import('./CompanyDocumentsPage'));
const AutoAssignTrackerPage = lazy(() => import("./AutoAssignTrackerPage"));
const AdminUsersPage = lazy(() => import("./AdminUsersPage"));
const SystemUsersPage = lazy(() => import("./SystemUsersPage"));
const SalesCalendarPage = lazy(() => import("./SalesCalendarPage"));
const PendingDuplicationsPage = lazy(() => import("./PendingDuplicationsPage"));
const LeadDuplicationRulesPage = lazy(() => import("./LeadDuplicationRulesPage"));
const PrioritiesPage = lazy(() => import("./PrioritiesPage"));
const PricingPage = lazy(() => import("./PricingPage"));
const SalesPerformancePage = lazy(() => import("./SalesPerformancePage"));
const ForemenPage = lazy(() => import("./ForemenPage"));
const ImpersonateUsersPage = lazy(() => import("./ImpersonateUsersPage"));
const ChatsPage = lazy(() => import("./UnifiedCommunicationsPage"));
const UnansweredMessagesPage = lazy(() => import("./UnansweredMessagesPage"));
const IgnoredCallNumbersPage = lazy(() => import("./IgnoredCallNumbersPage"));
const EmbedSitesPage = lazy(() => import("./EmbedSitesPage"));
const MessengerChatSettingsPage = lazy(() => import("./MessengerChatSettingsPage"));
const ReportsPage = lazy(() => import("./ReportsPage"));
const CustomerPageBookingsPage = lazy(() => import("./CustomerPageBookingsPage"));
const LeadsReportPage = lazy(() => import("./LeadsReportPage"));
const StatsPage = lazy(() => import("./StatsPage"));
const AccessHistoryPage = lazy(() => import("./AccessHistoryPage"));

const navLinkStyle = ({ isActive }: { isActive: boolean }): React.CSSProperties => ({
  color: isActive ? "#ffffff" : "#9dc9e8",
  fontSize: 14,
  fontWeight: isActive ? 600 : 400,
  padding: "0 16px",
  height: 52,
  display: "flex",
  alignItems: "center",
  textDecoration: "none",
  borderBottom: isActive ? "2px solid #fff" : "2px solid transparent",
  whiteSpace: "nowrap",
});

function ProtectedRoutes() {
  const { token, loading, logout, user, isImpersonating, previousUser, stopImpersonating } = useAuth();
  const location = useLocation();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  useEffect(() => setMobileMenuOpen(false), [location.pathname]);
  // The tab's title: the page's name (a lead's page then names its client).
  useEffect(() => setPageTitle(pageName(location.pathname)), [location.pathname]);
  const [uiMode, setUiModeState] = useState(getUiMode);
  useEffect(() => onUiModeChange(setUiModeState), []);
  // Sales reps have only the new look (their Inbox is in it).
  const aurora = uiMode === "aurora" || user?.role === "sales_rep";
  const isDispatchUser = user?.role === "dispatch";
  const isForemanUser = user?.role === "foreman";
  const isDispatchAllowedPath =
    location.pathname === "/dispatch" ||
    location.pathname === "/sales-calendar" ||
    location.pathname === "/sales-performance" ||
    location.pathname === "/foremen" ||
    location.pathname === "/settings/impersonate" ||
    location.pathname === "/settings" ||
    location.pathname === "/change-password" ||
    /^\/leads\/[^/]+$/.test(location.pathname);
  if (loading) return <div style={{ padding: 24 }}>Loading…</div>;
  if (!token) return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  if (user?.must_change_password && !isImpersonating && location.pathname !== "/change-password") {
    return <Navigate to="/change-password" replace />;
  }
  const isForemanAllowedPath =
    location.pathname === "/dispatch" ||
    location.pathname === "/settings" ||
    location.pathname === "/change-password" ||
    /^\/leads\/[^/]+$/.test(location.pathname);
  if (isDispatchUser && !isDispatchAllowedPath) {
    return <Navigate to="/dispatch" replace />;
  }
  if (isForemanUser && !isForemanAllowedPath) {
    return <Navigate to="/dispatch" replace />;
  }
  // Sales reps don't see Pricing or Settings (their password stays at Change password).
  const isRepBlockedPath =
    location.pathname === "/pricing" ||
    location.pathname === "/settings" ||
    location.pathname.startsWith("/settings/") ||
    ["/admin-users", "/system-users", "/sales-reps", "/dispatch-users", "/foremen", "/assign-period", "/auto-assign-tracker"].includes(location.pathname);
  if (user?.role === "sales_rep" && isRepBlockedPath) {
    return <Navigate to="/" replace />;
  }
  const routes = (
        <Routes>
          <Route path="/" element={aurora ? <AuroraLeads /> : <LeadsList />} />
          <Route path="/chats" element={user?.role === "admin" ? (aurora ? <AuroraInbox /> : <ChatsPage />) : user?.role === "sales_rep" && aurora ? <AuroraInbox /> : <Navigate to="/" replace />} />
          <Route path="/sales-work-queue" element={user?.role === "admin" || user?.role === "sales_rep" ? <UnansweredMessagesPage /> : <Navigate to="/" replace />} />
          <Route path="/reports" element={user?.role === "admin" ? <Navigate to="/reports/booking-percentage" replace /> : <Navigate to="/" replace />} />
          <Route path="/reports/booking-percentage" element={user?.role === "admin" ? <ReportsPage /> : <Navigate to="/" replace />} />
          <Route path="/reports/customer-page-bookings" element={user?.role === "admin" ? <CustomerPageBookingsPage /> : <Navigate to="/" replace />} />
          <Route path="/reports/leads" element={user?.role === "admin" || user?.role === "sales_rep" ? <LeadsReportPage /> : <Navigate to="/" replace />} />
          <Route path="/walkthrough-requests" element={user?.role === "admin" ? <WalkthroughRequestsPage /> : <Navigate to="/" replace />} />
          <Route path="/stats" element={user?.role === "admin" ? <StatsPage /> : <Navigate to="/" replace />} />
          <Route path="/outreach" element={user?.role === "admin" ? <OutreachEventsPage /> : <Navigate to="/" replace />} />
          <Route path="/sales-calendar" element={<SalesCalendarPage />} />
          <Route path="/sales-performance" element={<SalesPerformancePage />} />
          <Route path="/assign-period" element={user?.role === "admin" ? <PeriodAssignPage /> : <Navigate to="/" replace />} />
          <Route path="/sales-reps" element={<SalesRepsPage />} />
          <Route path="/admin-users" element={<AdminUsersPage />} />
          <Route path="/system-users" element={user?.role === "admin" ? <SystemUsersPage /> : <Navigate to="/" replace />} />
          <Route path="/dispatch" element={<DispatchPage mode="calendar" />} />
          <Route path="/long-distance-trips" element={user?.role === "admin" ? <LongDistanceTripsPage /> : <Navigate to="/" replace />} />
          <Route path="/dispatch-users" element={<DispatchPage mode="manage" />} />
          <Route path="/foremen" element={<ForemenPage />} />
          <Route path="/settings/companies" element={<CompaniesPage />} />
          <Route path="/settings/documents" element={user?.role === 'admin' ? <CompanyDocumentsPage /> : <Navigate to="/settings" replace />} />
          <Route path="/settings/inventory-catalog" element={user?.role === "admin" ? <InventoryCatalogPage /> : <Navigate to="/settings" replace />} />
          <Route path="/settings/moving-terms" element={user?.role === "admin" ? <MovingTermsPage /> : <Navigate to="/settings" replace />} />
          <Route path="/settings/templates" element={<CompanyTemplatesPage />} />
          <Route path="/settings/email-templates" element={<CompanyTemplatesPage kind="email" />} />
          <Route path="/settings/meta-templates" element={<CompanyTemplatesPage kind="meta" />} />
          <Route path="/settings/message-templates" element={<MessageTemplatesPage />} />
          <Route path="/pending-duplications" element={<PendingDuplicationsPage />} />
          <Route path="/settings/pending-duplications" element={<Navigate to="/pending-duplications" replace />} />
          <Route path="/settings/priorities" element={user?.role === "admin" ? <PrioritiesPage /> : <Navigate to="/" replace />} />
          <Route path="/settings/duplication-rules" element={user?.role === "admin" ? <LeadDuplicationRulesPage /> : <Navigate to="/" replace />} />
          <Route path="/settings/embed-sites" element={user?.role === "admin" ? <EmbedSitesPage /> : <Navigate to="/" replace />} />
          <Route path="/settings/messenger-chat" element={<MessengerChatSettingsPage />} />
          <Route path="/settings/ignored-call-numbers" element={user?.role === "admin" ? <IgnoredCallNumbersPage /> : <Navigate to="/" replace />} />
          <Route path="/settings/impersonate" element={<ImpersonateUsersPage />} />
          <Route path="/settings/access-history" element={user?.role === "admin" ? <AccessHistoryPage /> : <Navigate to="/" replace />} />
          <Route path="/settings" element={aurora ? <AuroraSettings /> : <SettingsPage />} />
          <Route path="/pricing" element={<ErrorBoundary><PricingPage /></ErrorBoundary>} />
          <Route path="/auto-assign-tracker" element={<AutoAssignTrackerPage />} />
          <Route path="/leads/:leadId" element={<LeadDetail />} />
          <Route path="/change-password" element={<ChangePasswordPage />} />
          <Route path="*" element={<Navigate to={isDispatchUser || isForemanUser ? "/dispatch" : "/"} replace />} />
        </Routes>
  );
  // Admins and sales reps see their notices (a new Customer Activity event, a customer's new message...) on every page.
  const activityNotice = (user?.role === "admin" || user?.role === "sales_rep") && token ? <CustomerActivityNotice token={token} /> : null;
  const impersonationBanner = isImpersonating ? <div className="impersonation-banner"><span>Viewing CRM as <strong>{user?.name}</strong> ({user?.role}).</span><button className="slds-button" type="button" onClick={() => { stopImpersonating(); window.location.assign("/settings/impersonate"); }}>Return to {previousUser?.name || "Previous User"}</button></div> : null;
  if (aurora) return <AuroraShell banner={impersonationBanner} bell={activityNotice}>{routes}</AuroraShell>;
  return (
    <div className="crm-shell" style={{ display: "flex", flexDirection: "column", height: "100vh" }}>
      {impersonationBanner}
      {activityNotice}
      <nav className="crm-nav" style={{
        background: "#032d60",
        display: "flex",
        alignItems: "center",
        padding: "0 20px",
        height: 52,
        flexShrink: 0,
        boxShadow: "0 2px 4px rgba(0,0,0,.25)",
      }}>
        <span className="crm-brand" style={{ color: "#fff", fontWeight: 700, fontSize: 16, marginRight: 24, letterSpacing: "-0.2px", whiteSpace: "nowrap" }}>
          Moving CRM
        </span>
        <button
          type="button"
          className="slds-button crm-mobile-menu-button"
          aria-label={mobileMenuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={mobileMenuOpen}
          onClick={() => setMobileMenuOpen((open) => !open)}
        >
          <span aria-hidden="true">{mobileMenuOpen ? "×" : "☰"}</span>
        </button>
        <div className="crm-nav-links" style={{ display: "flex", flex: 1 }}>
          <MainNavigation role={user?.role} />
        </div>
        {user ? <GlobalLeadSearch /> : null}
        <div className="crm-user-actions" style={{ display: "flex", alignItems: "center", gap: 16 }}>
          {user && <span style={{ color: "#9dc9e8", fontSize: 13 }}>{user.name}</span>}
          {!isDispatchUser && !isImpersonating ? (
            <NavLink to="/change-password" style={({ isActive }) => ({ ...navLinkStyle({ isActive }), padding: "0 8px", fontSize: 13 })}>
              Change Password
            </NavLink>
          ) : null}
          {user ? <button type="button" className="slds-button" onClick={() => setUiMode("aurora")} style={{ background: "#ffffff", color: "#032d60", border: 0, borderRadius: 4, padding: "5px 12px", fontSize: 13, fontWeight: 600 }}>Switch to new look</button> : null}
          <button className="slds-button"
            onClick={logout}
            style={{
              background: "none", border: "1px solid rgba(255,255,255,.35)",
              color: "#fff", borderRadius: 4, padding: "5px 14px",
              fontSize: 13,
            }}
          >
            Sign Out
          </button>
        </div>
      </nav>
      {mobileMenuOpen ? (
        <>
          <button
            type="button"
            className="slds-button crm-mobile-menu-backdrop"
            aria-label="Close navigation menu"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="crm-mobile-menu" aria-label="Main navigation">
            <div className="crm-mobile-menu-user">
              <strong>{user?.name || "User"}</strong>
              <span>{user?.role || ""}</span>
            </div>
            <div className="crm-mobile-menu-links">
              <MainNavigation role={user?.role} mobile />
              {!isDispatchUser && !isImpersonating ? <NavLink to="/change-password">Change Password</NavLink> : null}
            </div>
            <button type="button" className="slds-button crm-mobile-signout" onClick={logout}>Sign Out</button>
          </aside>
        </>
      ) : null}
      <div className="crm-main" style={{ flex: 1, overflow: "auto", display: "flex", flexDirection: "column" }}>
        {routes}
      </div>
    </div>
  );
}

function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <ErrorBoundary>
          <Suspense fallback={<div style={{ padding: 24 }}>Loading…</div>}>
            <Routes>
              <Route path="/move/:accessId" element={<CustomerMovePage />} />
              <Route path="/liveswitch/callback" element={<LiveSwitchCallbackPage />} />
              <Route path="/login" element={getUiMode() === "aurora" ? <AuroraLogin /> : <LoginPage />} />
              <Route path="/*" element={<ProtectedRoutes />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
