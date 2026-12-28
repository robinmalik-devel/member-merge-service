from datetime import date, datetime, timezone

import pytest

from app import normalize
from tests.conftest import record

AS_OF = date(2026, 12, 17)


def clean(**changes):
    return normalize.member(record(**changes), as_of=AS_OF)


@pytest.mark.parametrize("value", ["Y", "yes", "TRUE", "1", " y ", True, 1])
def test_every_opt_out_spelling_counts(value):
    assert clean(outreach_opt_out=value).opted_out is True


@pytest.mark.parametrize("value", ["N", "no", "FALSE", "0", False, 0])
def test_every_opt_in_spelling_counts(value):
    member = clean(outreach_opt_out=value)
    assert member.opted_out is False and member.flags == ()


def test_blank_opt_out_is_contactable_but_flagged():
    for value in ("", "  ", None):
        member = clean(outreach_opt_out=value)
        assert member.opted_out is False and member.flags == ("opt_out_blank",)


def test_unknown_opt_out_wording_is_treated_as_opted_out():
    member = clean(outreach_opt_out="please stop")
    assert member.opted_out is True and member.flags == ("opt_out_unrecognised",)


@pytest.mark.parametrize("value", ["", None, "N/A", "000-000-0000", "5550100", "(407) 555-01"])
def test_unusable_phones_become_missing(value):
    member = clean(phone=value)
    assert member.phone is None and "phone_unusable" in member.flags


def test_phone_formats_agree():
    assert {clean(phone=p).phone for p in ("(555) 555-0101", "+1 555.555.0101", "5555550101")} == {"5555550101"}


@pytest.mark.parametrize("value", ["2026-11-01T10:00:00Z", "2026-11-01T05:00:00-05:00", "2026-11-01T04:00:00-06:00"])
def test_offsets_become_the_same_utc_time(value):
    assert clean(last_contact_at=value).last_contact_at == datetime(2026, 11, 1, 10, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", ["yesterday", "2026-11-01T10:00:00", 5])
def test_unusable_times_are_flagged_not_guessed(value):
    member = clean(last_contact_at=value)
    assert member.last_contact_at is None and "contact_time_unusable" in member.flags


def test_a_contact_after_the_business_date_is_flagged():
    assert "contact_time_in_future" in clean(last_contact_at="2026-12-19T06:00:00Z").flags
    assert "contact_time_in_future" not in clean(last_contact_at="2026-12-17T23:59:00Z").flags


@pytest.mark.parametrize("changes", [
    {"member_id": ""}, {"first_name": None}, {"last_name": " "}, {"birth_year": "1960"}, {"birth_year": 2050},
])
def test_unidentifiable_records_are_rejected(changes):
    with pytest.raises(normalize.BadRecord):
        normalize.member({**record(), **changes}, as_of=AS_OF)
