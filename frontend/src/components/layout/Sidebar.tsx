import { NavLink } from 'react-router-dom';
import {
  Activity,
  BookOpen,
  Briefcase,
  Hand,
  ClipboardCheck,
  ScrollText,
  Database,
  FileSpreadsheet,
  BadgeCheck,
  KeyRound,
  Layers,
  LayoutDashboard,
  Link2,
  Gauge,
  ShieldAlert,
  ShieldCheck,
  Settings,
  Shield,
  Users,
  UserCog,
  History,
  Workflow,
  FileCheck,
  Webhook,
} from 'lucide-react';
import type { ComponentType } from 'react';
import { Inbox, ListChecks, Wrench, CalendarClock, FileText } from 'lucide-react';
import { useAuth } from '../../auth/AuthContext';
import type { Role } from '../../api/types';

interface NavItem {
  to: string;
  label: string;
  roles?: Role[];
  icon: ComponentType<{ className?: string }>;
  adminOnly?: boolean;
}

interface NavGroup {
  label: string;
  items: NavItem[];
}

const GROUPS: NavGroup[] = [
  {
    label: 'Overview',
    // Reviewers are sent from "/" to /reviews (App.tsx HomeOrReviews), so the item is not offered to them.
    items: [{ to: '/', label: 'Dashboard', icon: LayoutDashboard, roles: ['admin', 'auditor'] }],
  },
  {
    label: 'Identity',
    items: [
      { to: '/identities', label: 'Identities', icon: Users, roles: ['admin', 'auditor'] },
      { to: '/identities/profiles', label: 'Identity Profiles', icon: FileSpreadsheet, roles: ['admin', 'auditor'] },
      { to: '/lifecycle', label: 'Lifecycle Events', icon: History, roles: ['admin', 'auditor'] },
    ],
  },
  {
    label: 'Sources',
    items: [
      { to: '/sources', label: 'Sources', icon: Database, roles: ['admin', 'auditor'] },
      { to: '/sources/export-schemas', label: 'Verified Export Schemas', icon: FileCheck, roles: ['admin'] },
      { to: '/syncs', label: 'Sync Runs', icon: Activity, roles: ['admin', 'auditor'] },
      { to: '/uncorrelated', label: 'Uncorrelated Accounts', icon: Link2, roles: ['admin', 'auditor'] },
    ],
  },
  {
    label: 'Access',
    items: [
      { to: '/entitlements', label: 'Entitlements', icon: KeyRound, roles: ['admin', 'auditor'] },
      { to: '/access-profiles', label: 'Access Profiles', icon: Layers, roles: ['admin', 'auditor'] },
      { to: '/business-roles', label: 'Business Roles', icon: Briefcase, roles: ['admin', 'auditor'] },
      { to: '/my-requests', label: 'My Requests', icon: Hand },
      { to: '/delegations', label: 'Delegations', icon: UserCog },
      { to: '/catalog', label: 'Role Catalog', icon: BookOpen },
    ],
  },
  {
    label: 'Compliance',
    items: [
      { to: '/policies', label: 'Policies', icon: ShieldCheck, roles: ['admin', 'auditor'] },
      { to: '/violations', label: 'Violations', icon: ShieldAlert, roles: ['admin', 'auditor'] },
      { to: '/risk', label: 'Risk', icon: Gauge, roles: ['admin', 'auditor'] },
      { to: '/campaigns', label: 'Campaigns', icon: ClipboardCheck, roles: ['admin', 'auditor'] },
      { to: '/campaign-templates', label: 'Campaign Templates', icon: CalendarClock, roles: ['admin', 'auditor'] },
      { to: '/role-certifications', label: 'Role Certifications', icon: BadgeCheck, roles: ['admin', 'auditor'] },
      { to: '/reports', label: 'Reports', icon: FileText, roles: ['admin', 'auditor'] },
      { to: '/reviews', label: 'My Reviews', icon: Inbox },
      { to: '/my-tasks', label: 'My Tasks', icon: Wrench },
      { to: '/remediation', label: 'Remediation', icon: ListChecks, roles: ['admin', 'auditor'] },
      { to: '/approvals', label: 'Approvals', icon: ClipboardCheck },
      { to: '/requests', label: 'Access Requests', icon: Hand, roles: ['admin', 'auditor'] },
      { to: '/automation', label: 'Automation', icon: Workflow, roles: ['admin', 'auditor'] },
      { to: '/audit', label: 'Audit Log', icon: ScrollText, roles: ['admin', 'auditor'] },
    ],
  },
  {
    label: 'Admin',
    items: [
      { to: '/users', label: 'Users & Roles', icon: Shield, adminOnly: true },
      { to: '/integrations', label: 'Integrations', icon: Webhook, adminOnly: true },
      { to: '/settings', label: 'Settings', icon: Settings, adminOnly: true },
    ],
  },
];

export function Sidebar({ collapsed }: { collapsed: boolean }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const role = user?.role ?? 'auditor';

  return (
    <aside
      className={`flex h-full flex-col border-r border-slate-200 bg-white transition-[width] duration-200 dark:border-slate-800 dark:bg-slate-900 ${
        collapsed ? 'w-[68px]' : 'w-60'
      }`}
    >
      <div className="flex h-16 items-center gap-3 border-b border-slate-200 px-4 dark:border-slate-800">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-card">
          <Shield className="h-5 w-5" />
        </div>
        {!collapsed ? (
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-slate-900 dark:text-slate-50">Simplified-IAM</p>
            <p className="truncate text-xs text-slate-500 dark:text-slate-400">Identity Governance</p>
          </div>
        ) : null}
      </div>
      <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
        {GROUPS.map((group) => {
          const items = group.items.filter(
            (item) => (!item.adminOnly || isAdmin) && (!item.roles || item.roles.includes(role)),
          );
          if (items.length === 0) return null;
          return (
            <div key={group.label}>
              {collapsed ? (
                <div className="mx-auto my-2 h-px w-6 bg-slate-200 dark:bg-slate-800" />
              ) : (
                <p className="px-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  {group.label}
                </p>
              )}
              <ul className="space-y-0.5">
                {items.map((item) => (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      end={item.to === '/'}
                      title={item.label}
                      className={({ isActive }) =>
                        `group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                          isActive
                            ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                            : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100'
                        } ${collapsed ? 'justify-center' : ''}`
                      }
                    >
                      {({ isActive }) => (
                        <>
                          {isActive ? (
                            <span className="absolute inset-y-1.5 left-0 w-[3px] rounded-r-full bg-indigo-600 dark:bg-indigo-400" />
                          ) : null}
                          <item.icon className={`h-[18px] w-[18px] shrink-0 ${isActive ? 'text-indigo-600 dark:text-indigo-400' : ''}`} />
                          {!collapsed ? <span className="truncate">{item.label}</span> : null}
                        </>
                      )}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </nav>
    </aside>
  );
}
