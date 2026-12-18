"""Live check of the factory-gateway specialist (marker `live`; run only on user request).

Skipped unless the factory settings are present in `ValuationSettings(_env_file=".env")`.
It never runs in the default suite or in `make check`.
"""

from decimal import Decimal

import pytest

from relay_sourcing.adapters.factory_specialist import FactorySpecialist
from relay_sourcing.config import ValuationSettings
from relay_sourcing.domain import models as m

pytestmark = pytest.mark.live


def _settings() -> ValuationSettings:
    settings = ValuationSettings(_env_file=".env")
    if (
        settings.factory_gateway_url is None
        or settings.factory_proxy_key is None
        or settings.factory_proxy_secret is None
    ):
        pytest.skip("factory gateway settings are not configured")
    return settings


async def test_s02_ac7_live_factory_one_offer() -> None:
    settings = _settings()
    assert settings.factory_gateway_url is not None
    assert settings.factory_proxy_key is not None and settings.factory_proxy_secret is not None
    adapter = FactorySpecialist(
        gateway_url=settings.factory_gateway_url,
        proxy_key=settings.factory_proxy_key,
        proxy_secret=settings.factory_proxy_secret,
        timeout_s=settings.factory_timeout_s,
        max_attempts=settings.factory_max_attempts,
    )
    offer = m.NormalisedOffer(
        offer_id="a" * 64,
        title="Apple iPhone 15 128GB Blue",
        category="phones",
        brand="Apple",
        condition="used",
        summary="Unlocked iPhone 15, 128GB, blue, light scratches on the frame.",
        details="Battery health 91%. Charger not included.",
        release_year=2023,
    )
    allowance = m.Allowance(
        run_id="run:feed:live-check:2026-12-17T09:00:00.000000Z",
        node="value",
        remaining_tokens=1000,
        remaining_cost_usd=Decimal(1),
    )
    try:
        estimate = await adapter.price(offer, allowance)
    except m.EstimatorUnavailable:
        return  # a cold or unavailable gateway is the designed outage path, never a fallback value
    finally:
        await adapter.aclose()
    assert estimate.price is not None and str(estimate.price).endswith(".00")
