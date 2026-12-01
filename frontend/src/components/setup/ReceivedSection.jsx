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
      description="When an RFI counts as received: the first time in its history that it matched this condition."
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
