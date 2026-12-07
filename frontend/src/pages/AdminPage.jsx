import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AppTitle } from "@/components/BrandMark";
import Toaster from "@/components/Toaster";
import { toastMsByKind, useToast } from "@/hooks/useToast";
import { readAdminLocation, readNumbersView, writeAdminLocation, writeNumbersView } from "@/lib/admin";
import ProjectsHealth from "@/components/admin/ProjectsHealth";
import FirmResponses from "@/components/admin/FirmResponses";
import ActivityLog from "@/components/admin/ActivityLog";
import SettingsOverview from "@/components/admin/SettingsOverview";
import ServerStats from "@/components/admin/ServerStats";
import FirmPeople from "@/components/admin/FirmPeople";

const ADMIN_TABS = [
  ["projects", "Projects"],
  ["people", "People"],
  ["activity", "Activity log"],
  ["settings", "Settings"],
  ["server", "Server"],
];

/** The page's title: matches the header entry ("Admin" / "Projects overview"). */
const adminTitle = (me) => (me?.isAdmin ? "Admin" : "Projects overview");

/**
 * Firm page (`?page=admin`): Admins get Projects, People (the NYA list), Activity log, Settings
 * and Server tabs;
 * Principals only the read-only Projects overview (no tab bar). The tab and the activity
 * filters live in the URL so a link reproduces the view.
 */
const toggleClass = (on) =>
  `rounded-md px-3 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-sky-600 ${on ? "bg-nya-wash text-nya-ink" : "text-slate-600 hover:bg-slate-50"}`;

/** Admins' Projects tab: "Sync health" (default) or "RFI numbers" (`?view=numbers`). */
function AdminProjects({ api, toast, onOpenSetup }) {
  const [numbers, setNumbers] = useState(readNumbersView);
  useEffect(() => writeNumbersView(numbers), [numbers]);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex w-fit gap-1 rounded-lg border border-slate-200 bg-white p-1" role="group" aria-label="Show">
        <button type="button" aria-pressed={!numbers} className={toggleClass(!numbers)} onClick={() => setNumbers(false)}>Sync health</button>
        <button type="button" aria-pressed={numbers} className={toggleClass(numbers)} onClick={() => setNumbers(true)}>RFI numbers</button>
      </div>
      {numbers ? <FirmResponses api={api} /> : <ProjectsHealth api={api} admin toast={toast} onOpenSetup={onOpenSetup} />}
    </div>
  );
}

export default function AdminPage({ api, me, onBack, backLabel = "Back", onLogout, initialTab, onOpenProjectSetup }) {
  const admin = !!me?.isAdmin;
  const [loc] = useState(() => readAdminLocation());
  const [tab, setTab] = useState(() => (admin ? initialTab || loc.tab : "projects"));
  const [filters, setFilters] = useState(loc.filters);
  const { toasts, toast, dismissToast, holdToast } = useToast({ durationMs: toastMsByKind });
  const headingRef = useRef(null);
  const title = adminTitle(me);

  useEffect(() => {
    const previous = document.title;
    document.title = `${title} · CA Document Manager`;
    headingRef.current?.focus();
    return () => { document.title = previous; };
  }, [title]);

  useEffect(() => {
    writeAdminLocation(tab, filters);
  }, [tab, filters]);

  return (
    <div className="min-h-dvh bg-nya-ground text-slate-900 selection:bg-nya-wash selection:text-nya-ink">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white px-6 py-4 shadow-sm">
          <div className="flex min-w-0 items-center gap-3">
            <AppTitle />
            <Button variant="ghost" size="sm" onClick={onBack} className="text-slate-600">
              <ArrowLeft aria-hidden="true" />
              {backLabel}
            </Button>
          </div>
          <div className="ml-auto flex items-center gap-3">
            {me?.name ? <span className="hidden text-sm text-slate-600 md:inline">{me.name}</span> : null}
            <Button variant="outline" onClick={onLogout} className="shadow-sm">Sign out</Button>
          </div>
        </header>

        <main className="mx-auto flex w-full max-w-7xl flex-col gap-4 pb-12">
          <h2 ref={headingRef} tabIndex={-1} className="px-1 text-2xl font-semibold tracking-tight focus:outline-none">
            {title}
          </h2>
          {admin ? (
            <Tabs value={tab} onValueChange={setTab} className="flex flex-col gap-4">
              <div className="overflow-x-auto">
                <TabsList className="h-10 rounded-md border border-nya-rule bg-white">
                  {ADMIN_TABS.map(([value, label]) => (
                    <TabsTrigger key={value} value={value} className="px-4 data-[state=active]:bg-nya-wash data-[state=active]:text-nya-ink data-[state=active]:shadow-none">
                      {label}
                    </TabsTrigger>
                  ))}
                </TabsList>
              </div>
              <TabsContent value="projects" className="mt-0">
                <AdminProjects api={api} toast={toast} onOpenSetup={onOpenProjectSetup} />
              </TabsContent>
              <TabsContent value="people" className="mt-0">
                <FirmPeople api={api} me={me} toast={toast} initialQuery={loc.who} onOpenProjectSetup={onOpenProjectSetup} />
              </TabsContent>
              <TabsContent value="activity" className="mt-0">
                <ActivityLog api={api} filters={filters} onFiltersChange={setFilters} toast={toast} />
              </TabsContent>
              <TabsContent value="settings" className="mt-0">
                <SettingsOverview api={api} toast={toast} />
              </TabsContent>
              <TabsContent value="server" className="mt-0">
                <ServerStats api={api} />
              </TabsContent>
            </Tabs>
          ) : (
            <div className="flex flex-col gap-4">
              <FirmResponses api={api} />
              <ProjectsHealth api={api} admin={false} toast={toast} />
            </div>
          )}
        </main>
      </div>
      <Toaster toasts={toasts} onDismiss={dismissToast} onHold={holdToast} />
    </div>
  );
}
