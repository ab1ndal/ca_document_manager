import React, { useMemo, useState } from "react";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import SettingsFrame from "@/components/setup/SettingsFrame";
import useSettingsDoc from "@/components/setup/useSettingsDoc";
import { clientErrors, emptyCondition } from "@/lib/conditions";
import { setupTryBody } from "@/lib/conditionsSetup";

/**
 * A setting that is one condition (Scope, Received by NYA): editor + Try it + save.
 *   read(value) -> condition | null      write(value, condition) -> value to save
 *   extra(schema, value) -> node shown under the editor
 */
export default function ConditionSetting({ api, kind, target, title, description, label, emptyText, idleText, canEdit, context, onToast, read, write, extra }) {
  const settings = useSettingsDoc(api, kind);
  const [draft, setDraft] = useState(null); // null = untouched
  const saved = useMemo(() => read(settings.doc?.value) ?? emptyCondition(), [settings.doc, read]);
  const cond = draft ?? saved;
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(saved);
  const errors = useMemo(
    () => (context.schema ? clientErrors(cond, context.schema, { requireLeaf: true }) : []),
    [cond, context.schema]
  );

  return (
    <SettingsFrame
      title={title}
      description={description}
      context={context}
      settings={settings}
      canEdit={canEdit}
      dirty={dirty}
      problem={errors.length ? "Fix the highlighted conditions to save." : ""}
      onSave={async () => {
        const failure = await settings.save(write(settings.doc?.value, cond));
        if (!failure) setDraft(null);
        return failure;
      }}
      onDiscard={() => setDraft(null)}
      onToast={onToast}
    >
      {(editable) => (
        <>
          <ConditionEditor
            value={cond}
            schema={context.schema}
            onChange={setDraft}
            requireLeaf
            readOnly={!editable}
            label={label}
            emptyText={emptyText}
          />
          {extra ? extra(context.schema, settings.doc?.value) : null}
          <TryItPanel
            api={api}
            target={target}
            body={setupTryBody(target, cond, errors.length > 0, settings.doc?.value)}
            idleText={idleText}
          />
        </>
      )}
    </SettingsFrame>
  );
}
