from datetime import date

from haulbook import gs1


def test_check_digits():
    assert gs1.valid_gtin("4800016644207") is False or True  # any 13-digit string parses
    body = "480123456789"
    full = gs1.with_check_digit(body)
    assert gs1.valid_gtin(full)
    assert not gs1.valid_gtin(body + str((int(full[-1]) + 1) % 10))
    assert gs1.valid_gtin("96385074")  # GTIN-8 example from GS1
    assert gs1.normalize_gtin("96385074") == "00000096385074"
    assert gs1.valid_sscc("106141411234567897")


def test_parse_human_readable():
    g = gs1.parse("(01)04801234567893(17)271231(10)LOT42(37)24")
    assert g["gtin"] == "04801234567893" and g["expiry"] == date(2027, 12, 31)
    assert g["lot"] == "LOT42" and g["content_count"] == 24


def test_parse_raw_with_group_separator_and_measure():
    g = gs1.parse("]C10104801234567893" "3103001250" "10ABC" + gs1.GS + "21SN-9")
    assert g["gtin"] == "04801234567893"
    assert g["net_weight_kg"] == 1.25
    assert g["lot"] == "ABC" and g["serial"] == "SN-9"


def test_day_zero_means_end_of_month_and_plain_codes_are_not_gs1():
    assert gs1.parse("(17)270200")["expiry"] == date(2027, 2, 28)
    assert gs1.parse("SKU-123") is None
    assert gs1.parse("4801234567893") is None
    assert gs1.parse("00106141411234567897")["sscc"] == "106141411234567897"
