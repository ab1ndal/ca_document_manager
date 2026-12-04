import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from "@/components/ui/select";
import { RotateCcw, Save } from "lucide-react";
import { AvailableFields, ColumnRows } from "@/components/columns/ColumnList";
import { DEFAULT_FIELDS } from "@/lib/fieldDefaults";
import { fillFieldTypes, sourceColumns, sourcePickerFields } from "@/lib/fieldCatalog";
import { lockedKeys } from "@/lib/columnsPanel";
import { addColumn } from "@/lib/viewsConfig";
import { TimeoutError } from "@/lib/api";
import { INCREMENTS, toIncrement } from "@/lib/increments";
import { isConditionsMode } from "@/lib/views";
// Conditions mode only: loaded on demand, so legacy pages never download the condition editor.
const ViewsConfig = React.lazy(() => import("@/components/ViewsConfig"));

const TIMEOUT_MS = 10000;

const defaultConfig = () => ({ searchTerm: "", fields: DEFAULT_FIELDS });

/**
 * Increment settings: per-increment search term + column list (the Table columns panel edits
 * the columns alone). Opens at once from the configs and field catalog the main page already
 * has, then refreshes both from the server (the catalog through `onReloadFields`). Columns
 * Project setup hides are listed greyed under "Hidden for this project" and stay in the saved
 * config, so un-hiding them restores them. Saving is only possible
 * after the server copy has loaded: the save writes every increment, so saving on top of an
 * empty or stale copy would overwrite the other increments.
 */
function IncrementConfigTab({
  api,
  onSave,
  onCancel,
  initialIncrement,
  initialConfigs,
  fieldSource,
  fieldsFailed,
  onReloadFields,
  onOpenSetupFields,
}) {
  // Open on the increment the user is working in on the main page, so edits
  // are saved to the increment they expect.
  const [selectedIncrement, setSelectedIncrement] = useState(() => toIncrement(initialIncrement));
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const allAttributes = useMemo(() => sourcePickerFields(fieldSource), [fieldSource]);
  const [configs, setConfigs] = useState(() => initialConfigs || {});
  const [currentConfig, setCurrentConfig] = useState(
    () => (initialConfigs || {})[selectedIncrement] || defaultConfig()
  );
  const [loaded, setLoaded] = useState(false); // server copy of the configs is in hand
  const [loadError, setLoadError] = useState(false);
  const touchedRef = useRef(false); // the user edited before the server copy arrived
  const selectedRef = useRef(selectedIncrement);
  useEffect(() => {
    selectedRef.current = selectedIncrement;
  }, [selectedIncrement]);

  const loadConfiguration = useCallback(async () => {
    setLoadError(false);
    try {
      const fresh = (await api.get("/config/increments", { timeoutMs: TIMEOUT_MS })) || {};
      setConfigs(fresh);
      if (!touchedRef.current) setCurrentConfig(fresh[selectedRef.current] || defaultConfig());
      setLoaded(true);
    } catch (err) {
      console.error("Failed to load configuration:", err);
      setLoadError(true);
    }
  }, [api]);

  useEffect(() => {
    loadConfiguration();
  }, [loadConfiguration]);

  // Fresh field catalog each time the tab opens (the main page holds it).
  useEffect(() => {
    onReloadFields?.();
  }, [onReloadFields]);

  const retryLoad = () => {
    onReloadFields?.();
    loadConfiguration();
  };

  // The columns as listed: catalog names for custom fields; hidden/unnamed ones left out.
  const shownFields = useMemo(
    () => sourceColumns(currentConfig.fields, fieldSource),
    [currentConfig.fields, fieldSource]
  );

  const edit = (update) => {
    touchedRef.current = true;
    setCurrentConfig(update);
  };

  const handleSearchTermChange = (value) => {
    edit(prev => ({
      ...prev,
      searchTerm: value
    }));
  };

  const savedConfigFor = (inc) => configs[inc] || defaultConfig();
  const isDirty = JSON.stringify(currentConfig) !== JSON.stringify(savedConfigFor(selectedIncrement));

  const confirmDiscard = (action) =>
    !isDirty || window.confirm(`You have unsaved changes to ${selectedIncrement}. Discard them and ${action}?`);

  const handleIncrementChange = (nextIncrement) => {
    if (nextIncrement === selectedIncrement) return;
    if (!confirmDiscard(`switch to ${nextIncrement}`)) return;
    setSaveError("");
    touchedRef.current = false;
    setSelectedIncrement(nextIncrement);
    setCurrentConfig(savedConfigFor(nextIncrement));
  };

  const handleCancel = () => {
    if (confirmDiscard("go back to the RFI list")) onCancel();
  };
  // Leaving for Project setup → Fields drops unsaved edits too: same check as Cancel.
  const openSetupFields = onOpenSetupFields
    ? () => {
        if (confirmDiscard("open Project setup")) onOpenSetupFields();
      }
    : null;

  const handleSave = async () => {
    if (!loaded) return;
    setSaving(true);
    setSaveError("");
    try {
      // Persist each field's type (v1-imported configs lack it) for every increment.
      const merged = { ...configs, [selectedIncrement]: currentConfig };
      const updatedConfigs = Object.fromEntries(
        Object.entries(merged).map(([inc, cfg]) => [
          inc,
          { ...cfg, fields: fillFieldTypes(cfg?.fields, allAttributes) },
        ])
      );

      await api.post("/config/increments", { configs: updatedConfigs }, { timeoutMs: TIMEOUT_MS });
      setConfigs(updatedConfigs);
      touchedRef.current = false;
      onSave(updatedConfigs);
    } catch (err) {
      console.error("Failed to save configuration:", err);
      setSaveError(
        err instanceof TimeoutError
          ? `Couldn't save ${selectedIncrement}: the server took too long. Your changes are still here; try again.`
          : `Couldn't save ${selectedIncrement}. Your changes are still here; try again.`
      );
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    edit(defaultConfig());
  };

  // Locks follow the saved copy: a required column saved as hidden keeps its switch.
  const savedFields = savedConfigFor(selectedIncrement).fields;
  const locked = useMemo(() => lockedKeys(savedFields), [savedFields]);

  const fieldCount = shownFields.length;

  return (
    <div className="flex h-full flex-col gap-5 rounded-2xl border border-slate-200 bg-slate-50 p-6">
      {/* Header Section */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-slate-900">Increment settings</h2>
          <p className="mt-1 text-sm text-slate-500">
            Search term and columns for each increment. Saved settings apply for everyone on the project.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Label htmlFor="config-increment" className="text-sm font-medium text-slate-700">Increment</Label>
          <Select value={selectedIncrement} onValueChange={handleIncrementChange}>
            <SelectTrigger id="config-increment" className="w-48 bg-white">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {INCREMENTS.map(inc => (
                <SelectItem key={inc} value={inc}>{inc}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          {isDirty ? null : (
            <Button variant="outline" onClick={onCancel}>
              Back to RFIs
            </Button>
          )}
        </div>
      </div>

      {loadError ? (
        <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900">
          <p className="flex-1">
            Couldn't load the saved settings, so saving is paused to avoid overwriting other increments.
          </p>
          <Button size="sm" variant="outline" onClick={retryLoad}>Retry</Button>
        </div>
      ) : null}

      {/* Search Term Section */}
      <Card className="border-sky-200 bg-sky-50/50 shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-base">
            <label htmlFor="config-search-term">Search term</label>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Input
            id="config-search-term"
            placeholder='Example: "embed plate" OR anchor'
            value={currentConfig.searchTerm}
            onChange={(e) => handleSearchTermChange(e.target.value)}
            className="bg-white font-mono text-sm"
            aria-describedby="config-search-hint"
          />
          <p id="config-search-hint" className="text-xs text-slate-600">
            Matches title, question and RFI#. Use OR between terms; quote phrases. Filled into Search when this increment is opened.
          </p>
        </CardContent>
      </Card>

      {/* Main Content */}
      <div className="flex min-h-0 flex-1 gap-5">
        {/* Columns - Left Panel */}
        <Card className="flex flex-1 flex-col border-slate-200 bg-white shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-lg">Columns ({fieldCount})</CardTitle>
            <p className="text-sm text-slate-500">
              Drag or use the arrows to reorder. Switch a column off to hide it.
            </p>
          </CardHeader>
          <CardContent className="flex-1 overflow-y-auto">
            <ColumnRows
              columns={currentConfig.fields}
              onChange={(fields) => edit((prev) => ({ ...prev, fields }))}
              fieldSource={fieldSource}
              locked={locked}
              onOpenSetupFields={openSetupFields}
              idPrefix="config-field"
            />
          </CardContent>
        </Card>

        {/* Available Attributes - Right Panel */}
        <Card className="flex w-96 flex-col border-slate-200 bg-white shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-lg">Available fields</CardTitle>
            <p className="text-sm text-slate-500">
              Click a field to add it as a column.
            </p>
          </CardHeader>
          <CardContent className="flex-1 overflow-y-auto">
            <AvailableFields
              columns={currentConfig.fields}
              fieldSource={fieldSource}
              fieldsFailed={fieldsFailed}
              onAdd={(f) => edit((prev) => ({ ...prev, fields: addColumn(prev.fields, f) }))}
            />
          </CardContent>
        </Card>
      </div>

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
        <div className="text-sm text-slate-600" aria-live="polite">
          {isDirty ? <span className="text-amber-700">Unsaved changes · </span> : null}
          Saves for <span className="font-semibold text-slate-800">{selectedIncrement}</span> · everyone on the project
          {!loaded && !loadError && <span className="ml-2 text-slate-500">· Loading saved settings…</span>}
          {saveError && <span role="alert" className="ml-2 text-rose-700">{saveError}</span>}
        </div>
        <div className="flex gap-3">
          <Button
            variant="outline"
            onClick={handleReset}
            title="Replace this increment's search term and columns with the defaults (not saved until you click Save)"
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            Reset to defaults
          </Button>
          {isDirty ? (
            <Button variant="outline" onClick={handleCancel}>
              Cancel
            </Button>
          ) : null}
          <Button
            variant="default"
            onClick={handleSave}
            disabled={saving || !loaded}
          >
            <Save className="h-4 w-4" aria-hidden="true" />
            {saving ? "Saving…" : `Save ${selectedIncrement}`}
          </Button>
        </div>
      </div>
    </div>
  );
}

/**
 * The full settings page behind the Columns panel's "More view settings". Conditions mode (`viewsListing.mode`): the Views tab. Otherwise today's
 * per-increment tab, unchanged.
 */
export default function ConfigTab({ viewsListing, onViewsSaved, initialViewId, ...props }) {
  if (isConditionsMode(viewsListing)) {
    return (
      <React.Suspense fallback={<p className="p-6 text-sm text-slate-500" role="status">Loading views…</p>}>
        <ViewsConfig
          api={props.api}
          initialListing={viewsListing}
          initialViewId={initialViewId}
          onOpenSetupFields={props.onOpenSetupFields}
          fieldSource={props.fieldSource}
          onReloadFields={props.onReloadFields}
          onCancel={props.onCancel}
          onSaved={onViewsSaved}
        />
      </React.Suspense>
    );
  }
  return <IncrementConfigTab {...props} />;
}
