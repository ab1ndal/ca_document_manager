// The project's views: INC 1-6 only (the old "Custom Search" view is retired).
export const INCREMENTS = ["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6"];
export const DEFAULT_INCREMENT = "INC 1";

/** A known view name, or the default for anything else (e.g. a stale "Custom Search"). */
export const toIncrement = (name) => (INCREMENTS.includes(name) ? name : DEFAULT_INCREMENT);
