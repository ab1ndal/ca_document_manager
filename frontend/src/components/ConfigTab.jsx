import React, { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from "@/components/ui/select";
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  GripVertical,
  Plus,
  RotateCcw,
  Save,
} from "lucide-react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { DEFAULT_FIELDS } from "@/lib/fieldDefaults";
import { withFieldTypes } from "@/lib/fieldTypes";
import { TimeoutError } from "@/lib/api";

const TIMEOUT_MS = 10000;
const INCREMENTS = ["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6", "Custom Search"];

const REQUIRED_KEYS = new Set(["customIdentifier", "title", "question", "createdAt", "dueDate"]);

const CATEGORY_LABELS = {
  core: "Core Fields",
  dates: "Date Fields",
  people: "People Fields",
  workflow: "Workflow Fields",
  location: "Location Fields",
  attachments: "Attachments",
  responses: "Responses",
  customAttributes: "Custom Attributes",
  other: "Other"
};

const defaultConfig = () => ({ searchTerm: "", fields: DEFAULT_FIELDS });
const renumber = (fields) => fields.map((field, idx) => ({ ...field, order: idx + 1 }));

/**
 * Per-increment search term + column list. Opens at once from the configs and field catalog
 * the main page already has, then refreshes both from the server. Saving is only possible
 * after the server copy has loaded: the save writes every increment, so saving on top of an
 * empty or stale copy would overwrite the other increments.
 */
export default function ConfigTab({ api, onSave, onCancel, initialIncrement, initialConfigs, fieldCatalog }) {
  // Open on the increment the user is working in on the main page, so edits
  // are saved to the increment they expect.
  const [selectedIncrement, setSelectedIncrement] = useState(
    INCREMENTS.includes(initialIncrement) ? initialIncrement : "Custom Search"
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [allAttributes, setAllAttributes] = useState(() => fieldCatalog || []);
  const [configs, setConfigs] = useState(() => initialConfigs || {});
  const [currentConfig, setCurrentConfig] = useState(
    () => (initialConfigs || {})[selectedIncrement] || defaultConfig()
  );
  const [expandedCategories, setExpandedCategories] = useState({
    core: true,
    dates: false,
    people: false,
    workflow: false,
    attachments: false,
    responses: false,
    customAttributes: true
  });
  const [loaded, setLoaded] = useState(false); // server copy of the configs is in hand
  const [loadError, setLoadError] = useState(false);
  const [draggedIndex, setDraggedIndex] = useState(null);
  const touchedRef = useRef(false); // the user edited before the server copy arrived
  const selectedRef = useRef(selectedIncrement);
  useEffect(() => {
    selectedRef.current = selectedIncrement;
  }, [selectedIncrement]);

  const loadConfiguration = useCallback(async () => {
    setLoadError(false);
    try {
      // Attributes and saved configs load in parallel.
      const [attrsData, savedConfigs] = await Promise.all([
        api.get("/api/rfis/attributes", { timeoutMs: TIMEOUT_MS }),
        api.get("/api/config/increments", { timeoutMs: TIMEOUT_MS }),
      ]);
      const attributes = Array.isArray(attrsData) ? attrsData : (attrsData?.attributes || []);
      const fresh = savedConfigs || {};
      setAllAttributes(attributes);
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

  const edit = (update) => {
    touchedRef.current = true;
    setCurrentConfig(update);
  };

  const toggleCategory = (category) => {
    setExpandedCategories(prev => ({
      ...prev,
      [category]: !prev[category]
    }));
  };

  const handleToggleField = (fieldKey) => {
    edit(prev => ({
      ...prev,
      fields: prev.fields.map(f =>
        f.key === fieldKey ? { ...f, enabled: !f.enabled } : f
      )
    }));
  };

  const handleAddField = (attribute) => {
    edit(prev => {
      const maxOrder = Math.max(...prev.fields.map(f => f.order), 0);
      return {
        ...prev,
        fields: [...prev.fields, {
          key: attribute.key,
          label: attribute.label,
          enabled: true,
          order: maxOrder + 1,
          type: attribute.type
        }]
      };
    });
  };

  const handleRemoveField = (fieldKey) => {
    if (REQUIRED_KEYS.has(fieldKey)) return;
    edit(prev => ({
      ...prev,
      fields: prev.fields.filter(f => f.key !== fieldKey)
    }));
  };

  // Keyboard-accessible alternative to drag-and-drop.
  const moveField = (index, delta) => {
    edit(prev => {
      const target = index + delta;
      if (target < 0 || target >= prev.fields.length) return prev;
      const next = [...prev.fields];
      [next[index], next[target]] = [next[target], next[index]];
      return { ...prev, fields: renumber(next) };
    });
  };

  const handleDragStart = (index) => {
    setDraggedIndex(index);
  };

  const handleDragOver = (e, index) => {
    e.preventDefault();
    if (draggedIndex === null || draggedIndex === index) return;

    const newFields = [...currentConfig.fields];
    const [draggedItem] = newFields.splice(draggedIndex, 1);
    newFields.splice(index, 0, draggedItem);
    edit(prev => ({ ...prev, fields: renumber(newFields) }));
    setDraggedIndex(index);
  };

  const handleDragEnd = () => {
    setDraggedIndex(null);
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
          { ...cfg, fields: withFieldTypes(cfg?.fields, allAttributes) },
        ])
      );

      await api.post("/api/config/increments", { configs: updatedConfigs }, { timeoutMs: TIMEOUT_MS });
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

  // Group attributes by category, leaving out those already selected.
  const selectedFieldKeys = new Set(currentConfig.fields.map(f => f.key));
  const availableByCategory = allAttributes.reduce((acc, attr) => {
    if (selectedFieldKeys.has(attr.key)) return acc;
    const category = attr.category || 'other';
    (acc[category] ||= []).push(attr);
    return acc;
  }, {});

  const fieldCount = currentConfig.fields.length;

  return (
    <div className="flex h-full flex-col gap-5 rounded-2xl border border-slate-200 bg-slate-50 p-6">
      {/* Header Section */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-slate-900">Table Configuration</h2>
          <p className="mt-1 text-sm text-slate-500">
            Search term and columns for each increment. Saved settings apply for everyone.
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
          <Button variant="outline" onClick={handleCancel}>
            Back to RFIs
          </Button>
        </div>
      </div>

      {loadError ? (
        <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900">
          <p className="flex-1">
            Couldn't load the saved settings, so saving is paused to avoid overwriting other increments.
          </p>
          <Button size="sm" variant="outline" onClick={loadConfiguration}>Retry</Button>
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
        {/* Selected Fields - Left Panel */}
        <Card className="flex flex-1 flex-col border-slate-200 bg-white shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-lg">Columns ({fieldCount})</CardTitle>
            <p className="text-sm text-slate-500">
              Drag or use the arrows to reorder. Untick to hide a column.
            </p>
          </CardHeader>
          <CardContent className="flex-1 space-y-2 overflow-y-auto">
            {fieldCount === 0 ? (
              <div className="py-12 text-center text-slate-500">
                <p>No columns selected</p>
                <p className="mt-1 text-xs">Add fields from Available fields.</p>
              </div>
            ) : (
              currentConfig.fields.map((field, index) => {
                const required = REQUIRED_KEYS.has(field.key);
                const checkboxId = `config-field-${index}`;
                return (
                  <div
                    key={field.key}
                    draggable
                    onDragStart={() => handleDragStart(index)}
                    onDragOver={(e) => handleDragOver(e, index)}
                    onDragEnd={handleDragEnd}
                    className={`group flex items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2 transition-colors hover:border-sky-300 ${
                      draggedIndex === index ? "opacity-50" : ""
                    }`}
                  >
                    <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-slate-400 group-hover:text-sky-600" aria-hidden="true" />
                    <span className="w-6 shrink-0 text-right text-xs tabular-nums text-slate-500">{index + 1}</span>

                    <Checkbox
                      id={checkboxId}
                      checked={field.enabled}
                      onCheckedChange={() => handleToggleField(field.key)}
                    />
                    <label
                      htmlFor={checkboxId}
                      className={`min-w-0 flex-1 truncate text-sm ${field.enabled ? "text-slate-800" : "text-slate-500"}`}
                      title={field.label}
                    >
                      {field.label}
                    </label>
                    {required ? <span className="text-xs text-slate-500">Required</span> : null}

                    <div className="flex items-center gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        disabled={index === 0}
                        onClick={() => moveField(index, -1)}
                        aria-label={`Move ${field.label} up`}
                      >
                        <ArrowUp aria-hidden="true" />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        disabled={index === fieldCount - 1}
                        onClick={() => moveField(index, 1)}
                        aria-label={`Move ${field.label} down`}
                      >
                        <ArrowDown aria-hidden="true" />
                      </Button>
                      {required ? null : (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => handleRemoveField(field.key)}
                          className="h-7 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                          aria-label={`Remove ${field.label}`}
                        >
                          Remove
                        </Button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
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
          <CardContent className="flex-1 space-y-2 overflow-y-auto">
            {allAttributes.length === 0 ? (
              <p className="py-12 text-center text-sm text-slate-500">
                {loadError ? "Fields couldn't be loaded." : "Loading fields…"}
              </p>
            ) : Object.keys(availableByCategory).length === 0 ? (
              <p className="py-12 text-center text-sm text-slate-500">All fields are already columns.</p>
            ) : (
              Object.entries(availableByCategory).map(([category, attrs]) => (
                <Collapsible
                  key={category}
                  open={expandedCategories[category]}
                  onOpenChange={() => toggleCategory(category)}
                >
                  <CollapsibleTrigger className="flex w-full items-center justify-between rounded-lg bg-slate-100 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">
                    <span>{CATEGORY_LABELS[category] || category}</span>
                    <span className="flex items-center gap-2">
                      <span className="text-xs font-normal text-slate-500">
                        {attrs.length}
                      </span>
                      {expandedCategories[category] ? (
                        <ChevronDown className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-4 w-4" aria-hidden="true" />
                      )}
                    </span>
                  </CollapsibleTrigger>
                  <CollapsibleContent className="mt-2 space-y-1">
                    {attrs.map((attr) => (
                      <Button
                        key={attr.key}
                        type="button"
                        variant="outline"
                        onClick={() => handleAddField(attr)}
                        className="w-full justify-start text-left"
                        aria-label={`Add ${attr.label} column`}
                      >
                        <Plus className="text-slate-500" aria-hidden="true" />
                        <span className="truncate">{attr.label}</span>
                      </Button>
                    ))}
                  </CollapsibleContent>
                </Collapsible>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
        <div className="text-sm text-slate-600" aria-live="polite">
          Editing <span className="font-semibold text-slate-800">{selectedIncrement}</span>
          {isDirty && <span className="ml-2 text-amber-700">· Unsaved changes</span>}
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
          <Button variant="outline" onClick={handleCancel}>
            Cancel
          </Button>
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
