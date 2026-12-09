import React from "react";
import ConditionSetting from "@/components/setup/ConditionSetting";
import { scopeCondition, withScopeCondition } from "@/lib/conditionsSetup";

/** Setup → Scope: which RFIs belong to the project's log. */
export default function ScopeSection({ api, canEdit, context, onToast }) {
  return (
    <ConditionSetting
      api={api}
      kind="scope"
      target="scope"
      title="Scope"
      description="Which RFIs belong to this project's log at all. An RFI shows in the views when it is in scope and received by NYA (below)."
      label="Scope"
      emptyText="Add at least one condition to say which RFIs are ours."
      idleText="Add a condition to see which RFIs the scope would include."
      canEdit={canEdit}
      context={context}
      onToast={onToast}
      read={scopeCondition}
      write={withScopeCondition}
    />
  );
}
