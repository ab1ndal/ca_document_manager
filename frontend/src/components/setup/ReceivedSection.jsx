import React from "react";
import ConditionSetting from "@/components/setup/ConditionSetting";
import { fallbackText, receivedCondition, withReceivedCondition } from "@/lib/conditionsSetup";

const extra = (schema, value) => {
  const text = fallbackText(value?.fallback, schema);
  return text ? (
    <p className="text-sm text-slate-500">
      The date is the first time an RFI matched in its history. If it never did, it falls back to: {text}.
    </p>
  ) : null;
};

/** Setup → Received by NYA: when an RFI counts as received by us. */
export default function ReceivedSection({ api, canEdit, context, onToast }) {
  return (
    <ConditionSetting
      api={api}
      kind="received"
      target="received"
      title="Received by NYA"
      description="When NYA took part in an RFI, and the date: the first time in its history it matched this rule (by default, NYA's connected ACC account is the assignee or a co-reviewer). Which NYA engineer has it is set in the app's Person column (e.g. “Engineer assigned”), not in ACC."
      label="Received by NYA"
      emptyText="Add at least one condition to say when an RFI is received."
      idleText="Add a condition to see how many received dates would change."
      canEdit={canEdit}
      context={context}
      onToast={onToast}
      read={receivedCondition}
      write={withReceivedCondition}
      extra={extra}
    />
  );
}
