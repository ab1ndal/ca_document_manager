// Shared default table fields, used when an increment has no saved config.
// `type` drives formatting in RFITable and ExportButton.
export const DEFAULT_FIELDS = [
  { key: "customIdentifier", label: "RFI#", order: 1, enabled: true, type: "string" },
  { key: "title", label: "Title", order: 2, enabled: true, type: "string" },
  { key: "question", label: "Question", order: 3, enabled: true, type: "string" },
  { key: "receivedByNyaAt", label: "Received by NYA", order: 4, enabled: true, type: "datetime" },
  { key: "nyaReviewDue", label: "NYA due (calculated)", order: 5, enabled: true, type: "date" },
  { key: "dueDate", label: "Due (ACC)", order: 6, enabled: true, type: "date" },
  { key: "respondedByNyaAt", label: "Responded by NYA", order: 7, enabled: true, type: "datetime" },
  { key: "status", label: "Status", order: 8, enabled: true, type: "string" }
];

export const getDefaultIncrementConfig = () => ({
  searchTerm: "",
  fields: DEFAULT_FIELDS.map((f) => ({ ...f }))
});
