import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import GatewayRequiredError, RateLimitError
from backend.app.providers.toolzerhub import (
    RequestBudget,
    ToolzerHubClient,
)


def make_client(tmp_path, handler):
    settings = Settings(
        _env_file=None,
        ads_live_requests_enabled=True,
        toolzerhub_api_key="legacy-test-key",
    )
    budget = RequestBudget(tmp_path / "budget.sqlite3", 5)
    client = ToolzerHubClient(
        settings=settings,
        transport=httpx.MockTransport(handler),
        budget=budget,
    )
    return client, budget


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation,args",
    [
        ("search_ads", ("test",)),
        ("get_ad_details", ("123", "456")),
        ("get_page_ads", ("456",)),
        ("get_credits", ()),
    ],
)
async def test_legacy_client_cannot_call_provider(
    tmp_path, operation, args
):
    def unexpected_request(request):
        pytest.fail("Legacy provider requests must be blocked")

    client, budget = make_client(tmp_path, unexpected_request)

    with pytest.raises(GatewayRequiredError):
        await getattr(client, operation)(*args)

    assert budget.used_today() == 0


def test_budget_persistence(tmp_path):
    path = tmp_path / "persistent.sqlite3"
    first = RequestBudget(path, 2)
    first.reserve()
    second = RequestBudget(path, 2)

    assert second.used_today() == 1
    assert second.reserve() == 2

    with pytest.raises(RateLimitError):
        second.reserve()
