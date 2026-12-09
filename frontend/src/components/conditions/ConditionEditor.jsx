import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { AlertCircle, ListPlus, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import ValuePicker from "@/components/conditions/ValuePicker";
import {
  FLAT_MATCH_CHOICES,
  GROUP_CHOICES,
  TAG_MATCH_CHOICES,
  addGroup,
  addLeaf,
  addPhrase,
  canAddGroup,
  changeField,
  changeMatch,
  changeOp,
  changeTagSet,
  chosenValues,
  clientErrors,
  conditionLines,
  datePatch,
  daysPatch,
  daysSuffix,
  dropUnknownValues,
  emptyCondition,
  errorsByPath,
  fieldChoices,
  flatLead,
  isFlatCondition,
  nodeGroup,
  onlyTagSet,
  opChoices,
  opInput,
  pathKey,
  removeNode,
  setGroupOp,
  tagSetChoices,
  toggleValue,
  updateLeaf,
  valueChoices,
  valueKey,
} from "@/lib/conditions";
import { cn } from "@/lib/utils";

/*
 * The shared condition editor (views, base filters, scope, received definition and piece 4's
 * highlight rules). Everything arrives through props; every word, tree edit and check comes
 * from lib/conditions.js. Fields, options, people and tags are shown by name only.
 *
 *   value       condition JSON ({v, kind, root}); null reads as an empty condition
 *   schema      GET /conditions/schema JSON (fields, statusGroups, people, tagSets, connection)
 *   onChange    (nextCondition) => void
 *   requireLeaf refuse an empty condition (base filters, scope, received, highlight rules)
 *   readOnly    plain-words view of the condition, no controls
 *   showErrors  show the editor's own checks inline (default true)
 *   label       accessible name of the editor
 *   emptyText   what an empty condition means in this place
 *
 * Flat by default: "Show RFIs that match [all / any] of these conditions:" and a list of rows.
 * Groups (and "None of") sit behind the "Advanced: groups" switch, which is on, and can't be
 * turned off, while the rule holds a group: a stored nested rule is never flattened. Showing
 * the editor or flipping the switch never changes the rule; only an edit calls onChange.
 * The switch is per rule shown: callers showing another rule (another view) give the editor a
 * new `key`, so the choice never carries over; it can't be flipped while read-only.
 */

const control =
  "h-8 rounded-md border-slate-300 bg-white text-sm shadow-sm hover:border-slate-400 focus:ring-2 focus:ring-sky-600/30 focus:border-sky-600";

function Chip({ children, onRemove, removeLabel, tone = "sky" }) {
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1 rounded-md border py-0.5 pl-2 pr-0.5 text-xs font-medium",
        tone === "sky" ? "border-sky-200 bg-sky-50 text-sky-900" : "border-amber-200 bg-amber-50 text-amber-900"
      )}
    >
      <span className="min-w-0 truncate">{children}</span>
      <button
        type="button"
        onClick={onRemove}
        aria-label={removeLabel}
        className="rounded p-0.5 opacity-70 hover:bg-white/70 hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600"
      >
        <X className="h-3 w-3" aria-hidden="true" />
      </button>
    </span>
  );
}

function ChosenChips({ leaf, schema, onPatch }) {
  const { chips, unknown } = chosenValues(leaf, schema);
  if (!chips.length && !unknown.count) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {chips.map((c) => (
        <Chip key={c.key} removeLabel={`Remove ${c.name}`} onRemove={() => onPatch(toggleValue(leaf, c.value))}>
          {c.name}
        </Chip>
      ))}
      {unknown.count ? (
        <Chip tone="amber" removeLabel="Remove the values that are no longer known" onRemove={() => onPatch(dropUnknownValues(leaf, schema))}>
          {unknown.text}
        </Chip>
      ) : null}
    </div>
  );
}

function ListValues({ leaf, schema, onPatch, label, describedBy, invalid }) {
  const choices = useMemo(() => valueChoices(leaf, schema), [leaf, schema]);
  const selected = useMemo(() => (Array.isArray(leaf.values) ? leaf.values : []).map(valueKey), [leaf.values]);
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <ValuePicker
        multiple
        label={label}
        choices={choices}
        selected={selected}
        placeholder="Add a value…"
        emptyText={choices.length ? "Nothing matches" : "No values to choose from"}
        describedBy={describedBy}
        invalid={invalid}
        onPick={(c) => onPatch(toggleValue(leaf, c.value))}
      />
      <ChosenChips leaf={leaf} schema={schema} onPatch={onPatch} />
    </div>
  );
}

function PhraseValues({ leaf, schema, onPatch, label, describedBy, invalid }) {
  const [draft, setDraft] = useState("");
  const commit = () => {
    const patch = addPhrase(leaf, draft);
    if (patch) onPatch(patch);
    setDraft("");
  };
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Input
        value={draft}
        aria-label={label}
        aria-describedby={describedBy}
        aria-invalid={invalid || undefined}
        placeholder="Type a phrase, press Enter"
        autoComplete="off"
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => draft.trim() && commit()}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          }
        }}
        className={control}
      />
      <ChosenChips leaf={leaf} schema={schema} onPatch={onPatch} />
    </div>
  );
}

function TagValues({ leaf, schema, onPatch, n, describedBy, invalid }) {
  const sets = tagSetChoices(schema);
  const known = sets.some((s) => s.id === leaf.tag);
  // One tag set and the row uses it: nothing to choose, so no select.
  const single = onlyTagSet(leaf, schema);
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex flex-wrap gap-2">
        {single ? null : (
          <Select value={known ? leaf.tag : ""} onValueChange={(id) => onPatch(changeTagSet(leaf, id))}>
            <SelectTrigger aria-label={`Tag for condition ${n}`} className={cn(control, "w-auto min-w-[7rem]")}>
              <SelectValue placeholder={sets.length ? "Choose a tag" : "No tags set up"} />
            </SelectTrigger>
            <SelectContent>
              {sets.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <Select value={leaf.match ?? ""} onValueChange={(m) => onPatch(changeMatch(leaf, m))}>
          <SelectTrigger aria-label={`How the tag must match, condition ${n}`} className={cn(control, "w-auto min-w-[9rem]")}>
            <SelectValue placeholder="Choose how" />
          </SelectTrigger>
          <SelectContent>
            {TAG_MATCH_CHOICES.map((c) => (
              <SelectItem key={c.match} value={c.match}>
                {c.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {leaf.match !== "none" && known ? (
        <ListValues leaf={leaf} schema={schema} onPatch={onPatch} label={`Tag values for condition ${n}`} describedBy={describedBy} invalid={invalid} />
      ) : null}
    </div>
  );
}

function ValueControl({ leaf, schema, onPatch, n, describedBy, invalid }) {
  const kind = opInput(leaf.op);
  const props = { leaf, schema, onPatch, describedBy, invalid };
  if (kind === "list") return <ListValues {...props} label={`Values for condition ${n}`} />;
  if (kind === "phrases") return <PhraseValues {...props} label={`Phrases for condition ${n}`} />;
  if (kind === "tag") return <TagValues {...props} n={n} />;
  if (kind === "days") {
    return (
      <div className="flex items-center gap-2">
        <Input
          type="number"
          inputMode="numeric"
          min={0}
          step={1}
          value={leaf.value ?? ""}
          aria-label={`Number of days for condition ${n}`}
          aria-describedby={describedBy}
          aria-invalid={invalid || undefined}
          onChange={(e) => onPatch(daysPatch(e.target.value))}
          className={cn(control, "w-24 tabular-nums")}
        />
        <span className="text-sm text-slate-600">{daysSuffix(leaf.op)}</span>
      </div>
    );
  }
  if (kind === "date") {
    return (
      <Input
        type="date"
        value={typeof leaf.value === "string" ? leaf.value : ""}
        aria-label={`Date for condition ${n}`}
        aria-describedby={describedBy}
        aria-invalid={invalid || undefined}
        onChange={(e) => onPatch(datePatch(e.target.value))}
        className={cn(control, "w-44 tabular-nums")}
      />
    );
  }
  return null;
}

function LeafRow({ leaf, path, n, ctx }) {
  const errorId = useId();
  const key = pathKey(path);
  const messages = ctx.showErrors ? ctx.errors[key] ?? [] : [];
  const invalid = messages.length > 0;
  const describedBy = invalid ? errorId : undefined;
  const fields = useMemo(() => fieldChoices(ctx.schema, leaf.field), [ctx.schema, leaf.field]);
  const ops = leaf.field ? opChoices(leaf.field, ctx.schema) : [];
  const patch = (p) => ctx.edit((c) => updateLeaf(c, path, p));
  return (
    <li className="flex flex-col gap-1.5">
      <div className="flex items-start gap-2">
        <div className="grid min-w-0 flex-1 grid-cols-1 gap-2 sm:grid-cols-[minmax(9rem,13rem)_minmax(8rem,12rem)_minmax(0,1fr)]">
          <ValuePicker
            label={`Field for condition ${n}`}
            choices={fields}
            selected={leaf.field ? [leaf.field] : []}
            placeholder="Choose a field"
            invalid={invalid && !leaf.field}
            describedBy={describedBy}
            focusKey={key}
            onPick={(f) => patch(changeField(leaf, f.key, ctx.schema))}
          />
          {leaf.field && !ops.length ? (
            <p className="self-center text-sm text-slate-500 sm:col-span-2">This field can't be checked here.</p>
          ) : (
            <Select
              value={ops.some((o) => o.op === leaf.op) ? leaf.op : ""}
              onValueChange={(op) => patch(changeOp(leaf, op, ctx.schema))}
              disabled={!leaf.field}
            >
              <SelectTrigger aria-label={`What to check for condition ${n}`} aria-describedby={describedBy} className={control}>
                <SelectValue placeholder={leaf.field ? "Choose what to check" : "Choose a field first"} />
              </SelectTrigger>
              <SelectContent>
                {ops.map((o) => (
                  <SelectItem key={o.op} value={o.op}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          <div className="min-w-0">
            {leaf.field ? <ValueControl leaf={leaf} schema={ctx.schema} onPatch={patch} n={n} describedBy={describedBy} invalid={invalid} /> : null}
          </div>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label="Remove condition"
          onClick={() => ctx.remove(path)}
          className="h-8 w-8 shrink-0 text-slate-500 hover:bg-rose-50 hover:text-rose-700"
        >
          <X aria-hidden="true" />
        </Button>
      </div>
      {invalid ? (
        <p id={errorId} className="flex items-center gap-1.5 text-xs text-rose-700">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {messages.join(" · ")}
        </p>
      ) : null}
    </li>
  );
}

function GroupNode({ node, path, ctx }) {
  const group = nodeGroup(node);
  const isRoot = path.length === 0;
  const key = pathKey(path);
  const depth = path.length;
  const n = ctx.number(path);
  const name = isRoot ? ctx.label : `group ${n}`;
  const flatRoot = isRoot && !ctx.advanced;
  const choices = flatRoot ? FLAT_MATCH_CHOICES : GROUP_CHOICES;
  return (
    <div
      role="group"
      aria-label={isRoot ? ctx.label : `Group ${n}`}
      className={cn(
        "flex flex-col gap-3",
        !isRoot && "rounded-xl border border-slate-200 p-3",
        !isRoot && (depth % 2 === 1 ? "bg-slate-50" : "bg-white")
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        {flatRoot ? <span className="whitespace-nowrap text-sm text-slate-700">{ctx.lead}</span> : null}
        <Select value={group.op ?? ""} onValueChange={(op) => ctx.edit((c) => setGroupOp(c, path, op))}>
          <SelectTrigger
            aria-label={`How the conditions in ${name} combine`}
            className={cn(control, "w-auto font-medium", flatRoot ? "min-w-[4.5rem]" : "min-w-[6.5rem]")}
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {choices.map((c) => (
              <SelectItem key={c.op} value={c.op}>
                {c.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="whitespace-nowrap text-sm text-slate-600">{flatRoot ? "of these conditions:" : "these conditions"}</span>
        {isRoot ? ctx.advancedSwitch : null}
        {!isRoot ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => ctx.remove(path)}
            className="ml-auto h-7 px-2 text-slate-500 hover:bg-rose-50 hover:text-rose-700"
          >
            <X aria-hidden="true" />
            Remove group
          </Button>
        ) : null}
      </div>
      {group.children.length ? (
        <ol className="flex flex-col gap-5 sm:gap-3">
          {group.children.map((child, i) => {
            const childPath = [...path, i];
            if (nodeGroup(child)) {
              return (
                <li key={pathKey(childPath)}>
                  <GroupNode node={child} path={childPath} ctx={ctx} />
                </li>
              );
            }
            return <LeafRow key={pathKey(childPath)} leaf={child && typeof child === "object" ? child : {}} path={childPath} n={ctx.number(childPath)} ctx={ctx} />;
          })}
        </ol>
      ) : (
        <p className="text-sm text-slate-500">{isRoot ? ctx.emptyText : "No conditions in this group yet."}</p>
      )}
      <div className="flex flex-wrap gap-1">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          data-focus-key={`add:${key}`}
          onClick={() => ctx.add(path)}
          className="h-7 px-2 text-sky-800 hover:bg-sky-50 hover:text-sky-900"
        >
          <Plus aria-hidden="true" />
          Add condition
        </Button>
        {ctx.advanced && canAddGroup(path) ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => ctx.addGroup(path)}
            className="h-7 px-2 text-sky-800 hover:bg-sky-50 hover:text-sky-900"
          >
            <ListPlus aria-hidden="true" />
            Add group
          </Button>
        ) : null}
      </div>
    </div>
  );
}

function ReadOnlyCondition({ cond, schema, label, emptyText }) {
  const lines = conditionLines(cond, schema, emptyText);
  return (
    <ul aria-label={label} className="flex flex-col gap-1 text-sm text-slate-800">
      {lines.map((line, i) => (
        <li
          key={i}
          style={{ paddingLeft: `${line.depth * 1.25}rem` }}
          className={cn(line.group ? "font-medium text-slate-600" : "text-pretty")}
        >
          {line.text}
        </li>
      ))}
    </ul>
  );
}

export default function ConditionEditor({
  value,
  schema,
  onChange,
  requireLeaf = false,
  readOnly = false,
  showErrors = true,
  label = "Conditions",
  emptyText = "No conditions — every RFI in scope is included.",
}) {
  // A root that isn't a group can't be edited; it starts again empty (the server refuses it anyway).
  const cond = nodeGroup(value?.root) ? value : emptyCondition();
  const root = useRef(null);
  const focusNext = useRef(null);
  const errors = useMemo(() => clientErrors(cond, schema, { requireLeaf }), [cond, schema, requireLeaf]);
  const switchId = useId();
  const flat = isFlatCondition(cond);
  // The switch is the user's choice; a rule with groups (or "None of" at the top) keeps it on.
  // It is never kept from a read-only showing: going read-only and back starts from the rule
  // again (a parent showing another rule, e.g. another view, remounts the editor by `key`).
  const [advancedChosen, setAdvancedChosen] = useState(!flat);
  const [wasReadOnly, setWasReadOnly] = useState(readOnly);
  if (wasReadOnly !== readOnly) {
    setWasReadOnly(readOnly);
    setAdvancedChosen(!flat);
  }
  const advanced = advancedChosen || !flat;
  const byPath = useMemo(() => errorsByPath(errors), [errors]);

  useEffect(() => {
    const target = focusNext.current;
    if (target == null || !root.current) return;
    focusNext.current = null;
    const el = [...root.current.querySelectorAll("[data-focus-key]")].find((x) => x.dataset.focusKey === target);
    el?.focus();
  });

  if (readOnly) {
    return <ReadOnlyCondition cond={cond} schema={schema} label={label} emptyText={emptyText} />;
  }

  const childCount = (path) => {
    let node = cond.root;
    for (const i of path) node = nodeGroup(node).children[i];
    return nodeGroup(node).children.length;
  };

  // Rules and groups are numbered in reading order across the whole tree, so every control's
  // label is unique ("Field for condition 3", "Group 2").
  const numbers = new Map();
  let rules = 0;
  let groups = 0;
  const walk = (node, path) => {
    const g = nodeGroup(node);
    if (!g) {
      rules += 1;
      numbers.set(pathKey(path), rules);
      return;
    }
    if (path.length) {
      groups += 1;
      numbers.set(pathKey(path), groups);
    }
    g.children.forEach((c, i) => walk(c, [...path, i]));
  };
  walk(cond.root, []);

  const advancedSwitch = (
    <div className="ml-auto flex items-center gap-2">
      <Switch
        id={switchId}
        checked={advanced}
        disabled={!flat || readOnly}
        onCheckedChange={(on) => {
          if (!readOnly) setAdvancedChosen(on);
        }}
        aria-describedby={flat ? undefined : `${switchId}-why`}
      />
      <label htmlFor={switchId} className="whitespace-nowrap text-sm text-slate-600">
        Advanced: groups
      </label>
      {flat ? null : (
        <span id={`${switchId}-why`} className="sr-only">
          Stays on while the rule has groups or uses None of.
        </span>
      )}
    </div>
  );

  const ctx = {
    schema,
    label,
    advanced,
    advancedSwitch,
    lead: flatLead(cond.kind),
    emptyText,
    showErrors,
    errors: byPath,
    number: (path) => numbers.get(pathKey(path)),
    edit: (fn) => onChange(fn(cond)),
    add: (path) => {
      focusNext.current = pathKey([...path, childCount(path)]);
      onChange(addLeaf(cond, path));
    },
    addGroup: (path) => {
      const at = [...path, childCount(path)];
      focusNext.current = pathKey([...at, 0]);
      onChange(addLeaf(addGroup(cond, path, "any"), at));
    },
    remove: (path) => {
      focusNext.current = `add:${pathKey(path.slice(0, -1))}`;
      onChange(removeNode(cond, path));
    },
  };

  const rootMessages = showErrors ? byPath[""] ?? [] : [];
  return (
    <div ref={root} className="flex flex-col gap-3">
      {rootMessages.length ? (
        <p className="flex items-center gap-1.5 text-sm text-rose-700">
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          {rootMessages.join(" · ")}
        </p>
      ) : null}
      <GroupNode node={cond.root} path={[]} ctx={ctx} />
    </div>
  );
}
