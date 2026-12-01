import React from "react";
import ScopeSection from "@/components/setup/ScopeSection";
import ReceivedSection from "@/components/setup/ReceivedSection";
import TagsSection from "@/components/setup/TagsSection";
import useConditionContext from "@/components/setup/useConditionContext";

/** Scope, Received by NYA and Tags: the mode and schema are read once and shared. */
export default function ConditionSettings({ api, canEdit, onToast }) {
  const context = useConditionContext(api);
  const props = { api, canEdit, context, onToast };
  return (
    <>
      <ScopeSection {...props} />
      <ReceivedSection {...props} />
      <TagsSection {...props} />
    </>
  );
}
