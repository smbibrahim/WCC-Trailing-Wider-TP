from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from app import price_to_tick


def test_round_price_to_tick():
    assert price_to_tick("123.456", Decimal("0.01")) == "123.46"
    assert price_to_tick("123.456", Decimal("0.01"), ROUND_FLOOR) == "123.45"
    assert price_to_tick("123.451", Decimal("0.01"), ROUND_CEILING) == "123.46"
