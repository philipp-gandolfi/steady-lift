"""Identifier, location and clock checks, with examples from the primary sources."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from steady_lift.visibility.checks import (
    air_waybill_id,
    bill_of_lading_id,
    container_digit,
    container_id,
    location_id,
    tcn_id,
    utc_text,
    utc_time,
)


def test_container_numbers_follow_iso_6346():
    # BIC's published example and a widely used sample number.
    assert container_digit("BICU123456") == 5
    assert container_id("BICU 123456 5") == "BICU1234565"
    assert container_id("CSQU3054383") == "CSQU3054383"
    assert container_id("csqu-305438-3") == "CSQU3054383"
    assert container_id("CSQU3054384") is None  # wrong check digit
    assert container_id("CSQX3054383") is None  # category must be U, J or Z
    assert container_id("CSQU305438") is None
    assert container_id("ČSQU3054383") is None
    with pytest.raises(ValueError):
        container_digit("CSQ305438")


def test_air_waybills_use_the_modulus_seven_check():
    # IATA's worked example: serial 1234567, check digit 1234567 mod 7 = 5.
    assert air_waybill_id("777-12345675") == "777-12345675"
    assert air_waybill_id("77712345675") == "777-12345675"
    assert air_waybill_id("777-12345676") is None
    assert air_waybill_id("777-1234567") is None


def test_tcn_has_seventeen_characters_and_no_i_or_o_in_position_16():
    assert tcn_id("W25G1U6330A001OXX") == "W25G1U6330A001OXX"
    assert tcn_id("w25g1u6330a001oxx") == "W25G1U6330A001OXX"
    assert tcn_id("W25G1U6330A0001OX") is None  # O in position 16
    assert tcn_id("W25G1U6330A0001IX") is None  # I in position 16
    assert tcn_id("W25G1U6330A001XX") is None  # 16 characters
    assert tcn_id("W25G1U6330A001-XX") is None


def test_locations_and_bills_of_lading():
    assert location_id("US SAV") == "USSAV"
    assert location_id(" debrv ") == "DEBRV"
    assert location_id("USSA1") is None  # digits 0 and 1 are not used
    assert location_id("USSAVX") is None
    assert bill_of_lading_id("demo-bl-000001") == "DEMO-BL-000001"
    assert bill_of_lading_id("BL 123") is None
    assert bill_of_lading_id("X" * 36) is None


def test_times_need_a_known_offset_and_become_utc():
    assert utc_time("2026-11-30T07:00:00-05:00") == datetime(2026, 11, 30, 12, tzinfo=UTC)
    assert utc_text(utc_time("2026-11-30T13:00:00.5+01:00")) == "2026-11-30T12:00:00.500000Z"
    for text in ("2026-11-30T07:00:00", "2026-11-30T07:00:00-00:00", "2026-11-30 07:00:00Z", ""):
        with pytest.raises(ValueError):
            utc_time(text)


def test_location_extract_from_unece_parts(tmp_path):
    from steady_lift.visibility.locations import extract, main, read_reference

    part = tmp_path / "part1.csv"
    part.write_text(
        ',"US","","UNITED STATES","UNITED STATES","","","","","","",""\n'
        ',"US","SAV","Savannah","Savannah","GA","1234----","AI","0001","","3205N 08106W",""\n'
        'X,"US","OLD","Old Town","Old Town","GA","1-------","AI","0001","","",""\n'
        ',"DE","BRV","Bremerhaven","Bremerhaven","HB","1234----","AI","0001","","",""\n'
    )
    out = tmp_path / "extract.csv"
    assert extract([part], {"USSAV"}, out) == 1
    assert read_reference(out) == frozenset({"USSAV"})
    assert main([str(part), "--all", "--out", str(out)]) == 0
    assert read_reference(out) == frozenset({"USSAV", "DEBRV"})
    with pytest.raises(ValueError, match="not found"):
        extract([part], {"USOLD"}, out)
    broken = tmp_path / "broken.csv"
    broken.write_text("a,b,c\n")
    with pytest.raises(ValueError, match="12-field"):
        extract([broken], None, out)
    bad = tmp_path / "bad.csv"
    bad.write_text("location_code,name,source_url\nUSSAV,Savannah,x\nUSSAV,Savannah,x\n")
    with pytest.raises(ValueError, match="duplicate"):
        read_reference(bad)
    with pytest.raises(SystemExit):
        main([str(part), "--code", "us-sav", "--out", str(out)])


def test_event_model_configuration_is_validated(tmp_path):
    import shutil

    import yaml

    from steady_lift.visibility.config import load_settings

    root = Path(__file__).resolve().parents[1]
    for change, message in (
        (lambda c: c["milestones"].pop("air"), "modes sea and air"),
        (lambda c: c["milestones"]["sea"].append("booked"), "distinct known event types"),
        (lambda c: c["generic"]["synonyms"].update(beam="teleported"), "known event type"),
        (lambda c: c["generic"]["time_types"].update(guess="rumoured"), "model's values"),
        (lambda c: c["references"]["sea"].append("tcn"), "references may list"),
        (lambda c: c["location_optional"].append("teleported"), "location_optional"),
    ):
        folder = tmp_path / message.replace(" ", "_")
        (folder / "config").mkdir(parents=True)
        shutil.copyfile(root / "config" / "thresholds.yaml", folder / "config" / "thresholds.yaml")
        config = yaml.safe_load((root / "config" / "visibility.yaml").read_text())
        change(config)
        (folder / "config" / "visibility.yaml").write_text(yaml.safe_dump(config))
        with pytest.raises(ValueError, match=message):
            load_settings(folder)
