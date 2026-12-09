import pytest

from parsers import parse_price


@pytest.mark.parametrize("raw,expected", [
    ("$1,299.00", 1299.00),
    ("1,299.00", 1299.00),
    ("$19.99", 19.99),
    ("€ 24,99", 24.99),
    ("1.299,99 €", 1299.99),
    ("£49.99", 49.99),
    ("$1,299", 1299.00),
    ("₹1,299.00", 1299.00),
    ("  $5.00  ", 5.00),
    ("Sale: $19.99", 19.99),
    ("$19.99 - $29.99", 19.99),  # ranges take the first price
    ("$0.99", 0.99),
    ("24,99", 24.99),            # bare EU decimal
    ("1.299", 1299.00),          # EU thousands
    ("€1.299.000", 1299000.00),  # EU thousands, several groups
    ("$.99", 0.99),              # leading-decimal price, no whole part
    ("€,99", 0.99),              # leading-decimal, EU separator
    ("-.50", -0.50),             # negative leading-decimal
    ("from $.99", 0.99),         # leading-decimal after a word
    ("1 299,00 €", 1299.00),     # space-grouped thousands
    ("1\u00a0299,00 €", 1299.00),  # non-breaking space group
    ("1\u202f299,00 €", 1299.00),  # narrow non-breaking space group
    ("1 299", 1299.00),          # space-grouped, no decimals
    ("1 299.00", 1299.00),       # space group with US decimal
    ("12 345 678,90", 12345678.90),  # several space groups
    ("2 500g", 2.00),            # size text: must not merge into 2500
    ("CHF 1'299.00", 1299.00),   # apostrophe-grouped thousands (Swiss)
    ("CHF 1\u2019299.00", 1299.00),  # curly-apostrophe variant
    ("12'345'678.90", 12345678.90),  # several apostrophe groups
    ("2'500g", 2.00),            # size text: must not merge into 2500
])
def test_parse_price(raw, expected):
    assert parse_price(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", [
    "",
    "   ",
    "Free",
    "out of stock",
    "price TBD",
    None,
])
def test_parse_price_rejects(raw):
    with pytest.raises(ValueError):
        parse_price(raw)
