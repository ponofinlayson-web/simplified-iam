import { Navigate, Route, Routes } from 'react-router-dom';
import { EntraCallback } from './views/EntraCallback';
import type { ReactNode } from 'react';
import { AppShell } from './components/layout/AppShell';
import { ErrorBoundary } from './components/ErrorBoundary';
import { PageSkeleton } from './components/ui';
import { useAuth } from './auth/AuthContext';
import type { Role } from './api/types';
import { Login } from './views/Login';
import { Setup } from './views/Setup';
import { ForcedPasswordChange } from './views/ForcedPasswordChange';
import { Dashboard } from './views/Dashboard';
import { Sources } from './views/Sources';
import { SourceWizard } from './views/SourceWizard';
import { ExportSchemas } from './views/ExportSchemas';
import { SourceDetail } from './views/SourceDetail';
import { Identities } from './views/Identities';
import { IdentityDetail } from './views/IdentityDetail';
import { LifecycleEvents } from './views/LifecycleEvents';
import { Automation } from './views/Automation';
import { IdentityProfiles } from './views/IdentityProfiles';
import { Entitlements } from './views/Entitlements';
import { AccessProfiles } from './views/AccessProfiles';
import { BusinessRoles } from './views/BusinessRoles';
import { RoleCertifications } from './views/RoleCertifications';
import { RoleCatalog } from './views/RoleCatalog';
import { Policies } from './views/Policies';
import { Violations } from './views/Violations';
import { Risk } from './views/Risk';
import { Campaigns } from './views/Campaigns';
import { CampaignDetail } from './views/CampaignDetail';
import { CampaignTemplates } from './views/CampaignTemplates';
import { Reports } from './views/Reports';
import { Integrations } from './views/Integrations';
import { MyReviews } from './views/MyReviews';
import { Approvals } from './views/Approvals';
import { AccessRequests } from './views/AccessRequests';
import { MyRequests } from './views/MyRequests';
import { Delegations } from './views/Delegations';
import { Remediation } from './views/Remediation';
import { RemediationDetail } from './views/RemediationDetail';
import { MyTasksPage } from './views/MyTasks';
import { Audit } from './views/Audit';
import { Users } from './views/Users';
import { Settings } from './views/Settings';
import { EmailLog } from './views/EmailLog';
import { SyncRuns } from './views/SyncRuns';
import { Uncorrelated } from './views/Uncorrelated';
import { MyAccess } from './views/MyAccess';
import { NotFound } from './views/NotFound';

function RequireAuth({
  children,
  adminOnly = false,
  roles,
  allowPasswordChange = false,
}: {
  children: ReactNode;
  adminOnly?: boolean;
  /** Restrict the route to these roles (admin and auditor for read-only admin pages). */
  roles?: Role[];
  allowPasswordChange?: boolean;
}) {
  const { user, loading } = useAuth();
  if (loading) return <PageSkeleton />;
  if (!user) return <Navigate to="/login" replace />;
  if (adminOnly && user.role !== 'admin') return <Navigate to="/" replace />;
  if (roles && !roles.includes(user.role)) return <Navigate to="/" replace />;
  if (user.must_change_password && !allowPasswordChange) {
    return <Navigate to="/change-password" replace />;
  }
  return <>{children}</>;
}

function HomeOrReviews() {
  const { user } = useAuth();
  return user?.role === 'reviewer' ? <Navigate to="/reviews" replace /> : <Dashboard />;
}

export function App() {
  return (
    <ErrorBoundary>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/auth/entra/callback" element={<EntraCallback />} />
        <Route path="/setup" element={<Setup />} />
        <Route
          path="/change-password"
          element={
            <RequireAuth allowPasswordChange>
              <ForcedPasswordChange />
            </RequireAuth>
          }
        />
        <Route
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<HomeOrReviews />} />
          <Route path="sources" element={<Sources />} />
          <Route path="sources/new" element={<SourceWizard />} />
            <Route path="sources/export-schemas" element={<RequireAuth adminOnly><ExportSchemas /></RequireAuth>} />
          <Route path="sources/:id" element={<SourceDetail />} />
          <Route path="identities" element={<Identities />} />
          <Route path="identities/profiles" element={<IdentityProfiles />} />
          <Route path="identities/:id" element={<IdentityDetail />} />
          <Route
            path="lifecycle"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <LifecycleEvents />
              </RequireAuth>
            }
          />
          <Route path="entitlements" element={<Entitlements />} />
          <Route path="access-profiles" element={<AccessProfiles />} />
          <Route
            path="business-roles"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <BusinessRoles />
              </RequireAuth>
            }
          />
          <Route
            path="role-certifications"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <RoleCertifications />
              </RequireAuth>
            }
          />
          <Route path="my-requests" element={<MyRequests />} />
          <Route path="my-requests/:id" element={<MyRequests />} />
          <Route path="delegations" element={<Delegations />} />
          <Route path="catalog" element={<RoleCatalog />} />
          <Route
            path="policies"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <Policies />
              </RequireAuth>
            }
          />
          <Route
            path="violations"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <Violations />
              </RequireAuth>
            }
          />
          <Route
            path="risk"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <Risk />
              </RequireAuth>
            }
          />
          <Route path="campaigns" element={<Campaigns />} />
          <Route path="campaigns/:id" element={<CampaignDetail />} />
          <Route
            path="campaign-templates"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <CampaignTemplates />
              </RequireAuth>
            }
          />
          <Route
            path="reports"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <Reports />
              </RequireAuth>
            }
          />
          <Route path="reviews" element={<MyReviews />} />
          <Route path="my-tasks" element={<MyTasksPage />} />
          <Route path="remediation" element={<Remediation />} />
          <Route path="remediation/:id" element={<RemediationDetail />} />
          <Route path="approvals" element={<Approvals />} />
          <Route
            path="requests"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <AccessRequests />
              </RequireAuth>
            }
          />
          <Route
            path="requests/:id"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <AccessRequests />
              </RequireAuth>
            }
          />
          <Route
            path="automation"
            element={
              <RequireAuth roles={['admin', 'auditor']}>
                <Automation />
              </RequireAuth>
            }
          />
          <Route path="audit" element={<Audit />} />
          <Route
            path="integrations"
            element={
              <RequireAuth adminOnly>
                <Integrations />
              </RequireAuth>
            }
          />
          <Route
            path="users"
            element={
              <RequireAuth adminOnly>
                <Users />
              </RequireAuth>
            }
          />
          <Route
            path="settings"
            element={
              <RequireAuth adminOnly>
                <Settings />
              </RequireAuth>
            }
          />
          <Route
            path="email/log"
            element={
              <RequireAuth adminOnly={false}>
                <EmailLog />
              </RequireAuth>
            }
          />
          <Route path="syncs" element={<SyncRuns />} />
          <Route path="uncorrelated" element={<Uncorrelated />} />
          <Route path="profile" element={<MyAccess />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </ErrorBoundary>
  );
}
