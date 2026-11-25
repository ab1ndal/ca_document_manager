import React from "react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectTrigger, SelectContent, SelectItem, SelectValue } from "@/components/ui/select";

const INCREMENTS = ["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6", "Custom Search"];

// The Search button never stays disabled: a new search simply replaces the one in flight.
function FiltersPanel({ filters, setFilters, onIncrementChange, search, loadingResults }) {
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        search();
      }}
    >
      <div className="space-y-2">
        <Label htmlFor="filter-increment" className="text-xs font-semibold text-slate-600">
          Increment
        </Label>
        <Select
          value={filters.increment ?? "Custom Search"}
          onValueChange={(v) => onIncrementChange(v)}
        >
          <SelectTrigger id="filter-increment" className="bg-white/90">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {INCREMENTS.map((inc) => (
              <SelectItem key={inc} value={inc}>
                {inc}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label htmlFor="filter-search" className="text-xs font-semibold text-slate-600">
          Search
        </Label>
        <Input
          id="filter-search"
          type="search"
          placeholder="Search RFIs"
          className="bg-white/90"
          aria-describedby="filter-search-hint"
          value={filters.searchText}
          onChange={(e) =>
            setFilters((p) => ({ ...p, searchText: e.target.value }))
          }
        />
        <p id="filter-search-hint" className="text-xs text-slate-500">
          Matches title, question and RFI#. Use OR between terms; quote phrases.
        </p>
      </div>

      <Button type="submit" className="w-full shadow-sm">
        {loadingResults ? "Searching…" : "Search RFIs"}
      </Button>
    </form>
  );
}

export default FiltersPanel;
