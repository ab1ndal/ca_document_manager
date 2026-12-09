import React from "react";
// Loaded on demand, so the first paint never downloads the condition editor.
const ViewsConfig = React.lazy(() => import("@/components/ViewsConfig"));

/**
 * The full settings page behind the Columns panel's "More view settings" (and the setup page's
 * "Edit views"): the views editor. `onOpenColumns(viewId)` leaves it for Table columns on that
 * view (null when the user can't open Table columns here).
 */
export default function ConfigTab({
  api,
  viewsListing,
  initialViewId,
  onOpenColumns,
  onCancel,
  onViewsSaved,
}) {
  return (
    <React.Suspense fallback={<p className="p-6 text-sm text-slate-500" role="status">Loading views…</p>}>
      <ViewsConfig
        api={api}
        initialListing={viewsListing}
        initialViewId={initialViewId}
        onOpenColumns={onOpenColumns}
        onCancel={onCancel}
        onSaved={onViewsSaved}
      />
    </React.Suspense>
  );
}
