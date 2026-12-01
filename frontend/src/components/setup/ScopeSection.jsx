import React from "react";
import ConditionSetting from "@/components/setup/ConditionSetting";
import { scopeCondition, withScopeCondition } from "@/lib/conditionsSetup";

/** Setup → Scope: which RFIs belong to the project's log. */
export default function ScopeSection({ api, canEdit, onToast }) {
  return (
    <ConditionSetting
      api={api}
      kind="scope"
      target="scope"
      title="Scope"
      description="Which RFIs belong to this project's log. Every view starts from these."
      label="Scope"
      emptyText="Add at least one condition to say which RFIs are ours."
      idleText="Add a condition to see which RFIs the scope would include."
      canEdit={canEdit}
      onToast={onToast}
      read={scopeCondition}
      write={withScopeCondition}
    />
  );
}
