import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { SearchFilters } from "@/components/search/SearchFilters";

const noop = vi.fn();

function renderFilters(onSearch: (event: React.FormEvent) => void) {
  return render(
    <SearchFilters
      keyword="Áo nam"
      onKeywordChange={noop}
      exactMatch={false}
      onExactMatchChange={noop}
      onClearKeyword={noop}
      selectedPlatforms={[]}
      onTogglePlatform={noop}
      matchAllPlatforms={false}
      onMatchAllPlatformsChange={noop}
      onClearPlatforms={noop}
      filtersOpen={false}
      onFiltersOpenChange={noop}
      country=""
      onCountryChange={noop}
      mediaType="all"
      onMediaTypeChange={noop}
      activeStatus="all"
      onActiveStatusChange={noop}
      fanpageName=""
      onFanpageNameChange={noop}
      domainInput=""
      onDomainInputChange={noop}
      domainMode="exact"
      onDomainModeChange={noop}
      minRunningDays=""
      onMinRunningDaysChange={noop}
      burstMin=""
      onBurstMinChange={noop}
      scalingMin=""
      onScalingMinChange={noop}
      duplicateMin=""
      onDuplicateMinChange={noop}
      canAdvanced={false}
      activeFilters={[]}
      onClearAllFilters={noop}
      busy={false}
      loadingMore={false}
      onSearch={onSearch}
      onRefresh={noop}
    />,
  );
}

describe("SearchFilters form submission", () => {
  it("wires the keyword input and button into one native form", () => {
    const onSearch = vi.fn((event: React.FormEvent) => event.preventDefault());
    renderFilters(onSearch);

    const input = screen.getByPlaceholderText(/Nhập từ khóa sản phẩm/i);
    const form = input.closest("form");
    expect(form).not.toBeNull();
    expect(screen.getByRole("button", { name: /^Tìm kiếm$/i })).toHaveAttribute("type", "submit");

    fireEvent.submit(form!);

    expect(onSearch).toHaveBeenCalledTimes(1);
  });
});
