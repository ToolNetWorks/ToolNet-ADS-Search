# Unified Multi-Platform ADS Gateway Integration

## Overview

This document describes the integration of the Unified Multi-Platform ADS Gateway contract between ToolNet ADS API and ToolNet ADS Search. The contract standardizes six Meta platforms across all providers with proper `publisher_platforms` (ad distribution platforms) and `messaging_destinations` (click-to-message destinations) support.

**ADS API Commit:** `19e3d5b` (feat: Unified Multi-Platform ADS Gateway)
**ADS Search Integration:** Completed with all offline tests passing (946 passed, 81 skipped)

---

## Platform Contract

### Six Standardized Meta Platforms

| Platform | Description | Publisher Platform | Messaging Destination |
|----------|-------------|-------------------|----------------------|
| `facebook` | Facebook Feed, Stories, Reels | ✅ | ❌ |
| `instagram` | Instagram Feed, Stories, Reels | ✅ | ❌ |
| `whatsapp` | WhatsApp Business | ✅ | ✅ (as `whatsapp`) |
| `messenger` | Messenger | ✅ | ✅ (as `messenger`) |
| `threads` | Threads | ✅ | ❌ |
| `audience_network` | Meta Audience Network | ✅ | ❌ |

**Messaging Destination Apps** (where messages go when user clicks CTA):
- `whatsapp` — Click-to-WhatsApp
- `messenger` — Click-to-Messenger
- `instagram_direct` — Click-to-Instagram Direct

### Key Distinction

> **`publisher_platforms`** = Where the ad runs (distribution platforms)
> **`messaging_destinations`** = Where messages go (CTA destination apps)

These are **independent**. An ad can run on Facebook/Instagram but have a WhatsApp CTA:
```json
{
  "publisher_platforms": ["facebook", "instagram"],
  "messaging_destinations": ["whatsapp"]
}
```

---

## ADS API Contract (Upstream)

### Request Schema (`SearchRequest`, `PageRequest`)

```python
publisher_platforms: str | list[str] | None = Field(default=None, max_length=120)
```

- Accepts **both** comma-separated string (legacy) and `list[str]` (new)
- Normalization: lowercase, deduplicate, validate against `VALID_PUBLISHER_PLATFORMS`
- Default: `None` → search all platforms (no filter sent upstream)
- Method: `get_publisher_platforms_param()` → comma-separated string for upstream APIs

### Response Schema (`NormalizedAd`)

```python
publisher_platforms: list[str] = Field(default_factory=list)  # Ad distribution platforms
messaging_destinations: list[str] = Field(default_factory=list)  # CTA destination apps
```

---

## Provider Capabilities

| Provider | `publisher_platforms` Filter | Response Fields | Notes |
|----------|------------------------------|-----------------|-------|
| **Meta Official** | ✅ Verified Graph API filter | `publisher_platforms`, `messaging_destination` | Always returns both fields |
| **SerpApi** | ✅ Existing multi-platform support | `publisher_platforms`, `messaging_destination` | Accepts list[str] |
| **ToolzerHub** | ❌ Rejects with `FILTER_NOT_SUPPORTED` | `publisher_platform`, `messaging_destination` | Documents limitation |
| **RapidAPI** | ⚠️ Only if endpoint config maps it | Depends on upstream | Validates against `parameter_map` |

---

## ADS Search Changes

### 1. Schemas (`backend/app/schemas/ads.py`)

**Before:**
```python
platforms: list[str] = Field(default_factory=list)
message_destination_app: MessageDestinationApp | None = None
```

**After:**
```python
# Renamed to match ADS API contract
publisher_platforms: list[str] = Field(default_factory=list)

# New multi-value field
messaging_destinations: list[MessageDestinationApp] = Field(default_factory=list)

# Legacy single-value field (deprecated, kept for backward compatibility)
message_destination_app: MessageDestinationApp | None = None
```

### 2. Gateway Schemas (`backend/app/providers/gateway/schemas.py`)

```python
class SearchRequest(GatewayRequest):
    publisher_platforms: str | list[str] | None = Field(default=None, max_length=120)
    
    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, value):
        return _normalize_publisher_platforms(value)
    
    def get_publisher_platforms_param(self) -> str | None:
        platforms = self.publisher_platforms
        if platforms:
            return ",".join(platforms)
        return None
```

Same for `PageRequest`.

### 3. Provider Capabilities (`backend/app/services/search/filters.py`)

```python
META_OFFICIAL_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page", "details"}),
    filters=frozenset({
        "country", "active_status", "media_type", "exact_match",
        "page_size", "cursor", "publisher_platforms", "ad_type"
    }),
    max_page_size=100,
)

SERPAPI_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page"}),
    filters=frozenset({
        "country", "active_status", "media_type", "exact_match",
        "page_size", "cursor", "publisher_platforms", "page_id",
        "ad_type", "content_languages", "start_date", "end_date", "sort_by"
    }),
    max_page_size=30,
)

TOOLZERHUB_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page", "details"}),
    filters=frozenset({
        "country", "active_status", "media_type", "exact_match",
        "page_size", "cursor"
        # NO publisher_platforms filter
    }),
    max_page_size=10,
)

RAPIDAPI_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page"}),
    filters=frozenset({
        "country", "active_status", "media_type", "page_size",
        "cursor", "publisher_platforms"  # Only if endpoint config maps it
    }),
    max_page_size=100,
)
```

### 4. Local Search Filters (`backend/app/services/search/local_schemas.py`)

- Already had `publisher_platforms: list[str]` with validation
- Updated to accept both `list[str]` and comma-separated string
- Validates against `META_PUBLISHER_PLATFORMS` (6 platforms)

### 5. Gateway Client (`backend/app/providers/gateway/client.py`)

```python
async def search_ads(self, ..., publisher_platforms: list[str] | str | None = None):
    request = self._validate_request(SearchRequest, ..., publisher_platforms=publisher_platforms)
    return await self._request("POST", "/ads/search", request)

async def get_page_ads(self, ..., publisher_platforms: list[str] | str | None = None):
    request = self._validate_request(PageRequest, ..., publisher_platforms=publisher_platforms)
    return await self._request("POST", "/ads/page", request)
```

### 6. Search Service (`backend/app/services/search/service.py`)

Passes all query fields including `publisher_platforms` to gateway:
```python
response = await self.gateway.search_ads(**query.model_dump(exclude={"mode"}))
```

### 7. Orchestration (`backend/app/services/search/orchestration.py`)

Builds gateway query with publisher_platforms if provider supports it:
```python
publisher_platforms = None
if "publisher_platforms" in capabilities.filters and query.filters.publisher_platforms:
    publisher_platforms = query.filters.publisher_platforms

return SearchQuery(..., publisher_platforms=publisher_platforms)
```

### 8. Collector / Deduplication (`backend/app/services/collector/deduplication.py`)

- Reads `publisher_platforms` from `NormalizedAd` (not legacy `platforms`)
- Reads `messaging_destinations` from `NormalizedAd`
- Stores both in observation metadata via `build_observation_metadata()`

### 9. Provenance (`backend/app/services/collector/provenance.py`)

```python
def build_observation_metadata(..., messaging_destinations: list[str] | None = None):
    if messaging_destinations:
        metadata["messaging_destinations"] = sorted(
            {item.strip().casefold() for item in messaging_destinations 
             if item.strip() and item.strip().casefold() in VALID_MESSAGING_DESTINATIONS}
        )[:20]
```

### 10. Database Models (`backend/app/models/_types.py`)

- Added `messaging_destinations` to `OBSERVATION_METADATA_KEYS`
- Updated `safe_source_metadata()` to handle list validation

---

## Database Schema

### Advertisements Table

```sql
publisher_platforms JSONB NOT NULL DEFAULT '[]'  -- GIN indexed
```

- Stores lowercase, deduplicated, sorted platform list
- Validated by model validator: `sorted({platform.strip().casefold() for platform in value})`

### Observations Table

```sql
source_metadata JSONB  -- Contains:
  - publisher_platforms: list[str]
  - message_destination_app: str (legacy)
  - messaging_destinations: list[str]  -- NEW
  - country_code, language, etc.
```

---

## Frontend Integration (TASK 17)

### Filter UI
- Default: **All Platforms** (no filter sent)
- Multi-select: checkbox/dropdown for 6 platforms
- Platform icons with brand colors:
  - Facebook: `#1877F2`
  - Instagram: `#E4405F` (gradient)
  - WhatsApp: `#25D366`
  - Messenger: `#0084FF`
  - Threads: `#000000`
  - Audience Network: `#1877F2` (Meta blue)

### ADS Card Display
- Shows platform icons in badge row
- Tooltip shows full platform names
- Messaging destination shown separately (e.g., "Click-to-WhatsApp")

### Search Behavior
- No requirement to select platform before searching
- Local-first filtering applied before any upstream call
- Results deduplicated by `(platform, library_id)` — one card per ad

---

## Testing

### Unit Tests (All Passing)
- Schema validation: list[str] and string input
- Normalization: lowercase, deduplicate, validate
- FilterValidator: provider capabilities enforced
- Gateway client: parameter passing
- Search service: end-to-end flow
- Collector: observation metadata includes messaging_destinations

### Key Test Cases
```python
# Default all platforms
SearchRequest(keyword="test")  # publisher_platforms=None

# Single platform
SearchRequest(keyword="test", publisher_platforms=["facebook"])

# Multi-platform
SearchRequest(keyword="test", publisher_platforms=["facebook", "instagram", "whatsapp"])

# Backward compatibility (string)
SearchRequest(keyword="test", publisher_platforms="facebook,instagram")

# Invalid platform rejected
SearchRequest(keyword="test", publisher_platforms=["invalid"])  # ValueError

# ToolzerHub rejects filter
FilterValidator().validate(query_with_platforms, "search")  # UnsupportedFilterError
```

### Test Coverage
- **946 tests passed**, 81 skipped
- No live API calls, no credit consumption
- All existing tests updated for new schema fields

---

## Migration Notes

### Backward Compatibility
1. **String input** still accepted for `publisher_platforms` (comma-separated)
2. **Legacy `platforms` field** in old data mapped to `publisher_platforms` in normalizer
3. **`message_destination_app`** still populated from first item of `messaging_destinations` if present
4. **No database migration required** — existing `publisher_platforms` JSONB column unchanged

### Data Flow
```
ADS API Response
    ↓
Gateway Normalizer (provider-specific)
    ↓
NormalizedAd {publisher_platforms, messaging_destinations}
    ↓
Search Service / Local Search
    ↓
Collector Ingestion
    ↓
Observation source_metadata {publisher_platforms, messaging_destinations}
    ↓
Database (Advertisement.publisher_platforms, Observation.source_metadata)
```

---

## Verification Checklist

- [x] ADS API contract: `publisher_platforms` list[str] in requests
- [x] ADS API contract: `publisher_platforms` + `messaging_destinations` in responses
- [x] Provider capabilities documented per provider
- [x] SearchRequest/PageRequest accept list[str] and string
- [x] Normalization: lowercase, deduplicate, validate
- [x] Default: all platforms (no filter sent)
- [x] Local Search filters support publisher_platforms
- [x] Gateway client passes publisher_platforms
- [x] FilterValidator enforces provider capabilities
- [x] Collector stores messaging_destinations in metadata
- [x] Database models allow messaging_destinations
- [x] All 946 tests pass
- [x] No live API calls in tests
- [x] Documentation updated (MASTER_PLAN, ARCHITECTURE, this file)

---

## References

- ADS API Implementation: `ToolNet-ADS-API` commit `19e3d5b`
- MASTER_PLAN.md: "Unified Multi-Platform ADS Search" section
- ARCHITECTURE.md: "Unified Multi-Platform ADS Search contract" section
- TASK 17 Dashboard: Filter UI specification