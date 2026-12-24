"""Matching Mój Licznik devices by PPE."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.energa_ebok import entity
from custom_components.energa_ebok.api import EnergaAddress, EnergaPpe
from custom_components.energa_ebok.const import DOMAIN
from custom_components.energa_ebok.entity import account_device, meter_match, object_id

from .conftest import METER, PPE

PPE_ENTRY = EnergaPpe(PPE, EnergaAddress.from_api(None), meter_number=METER)


def test_energa_my_meter_by_ppe_identifier():
    # thedeemling/hass-energa-my-meter: the PPE is the identifier
    assert meter_match("energa_my_meter", {("energa_my_meter", PPE)}, ("Dom (PPE x)",), PPE_ENTRY) == 0


def test_energa_mobile_by_ppe_in_model():
    # ergo5/hass-energa-my-meter-api: meter number identifier, PPE in the model
    assert meter_match("energa_mobile", {("energa_mobile", METER)}, (f"PPE: {PPE}", None), PPE_ENTRY) == 1


def test_replaced_meter_still_matches_by_ppe():
    assert meter_match("energa_mobile", {("energa_mobile", "99999999")}, (f"PPE: {PPE}",), PPE_ENTRY) == 1


def test_energa_mobile_net_fork_by_meter_number():
    # lkusinski/hass-energa-my-meter-api-net: same device, but its binary sensors
    # set the model to "Licznik zdalnego odczytu", so the PPE may be gone
    labels = ("Licznik zdalnego odczytu", f"Energa {METER}")
    assert meter_match("energa_mobile", {("energa_mobile", METER)}, labels, PPE_ENTRY) == 2


def test_meter_number_only():
    assert meter_match("energa_mobile", {("energa_mobile", METER)}, (None,), PPE_ENTRY) == 2


def test_other_ppe_does_not_match():
    assert meter_match("energa_mobile", {("energa_mobile", "1")}, ("PPE: 590000000000000002",), PPE_ENTRY) is None
    # identifiers of another integration don't count
    assert meter_match("energa_mobile", {("other", PPE)}, (None,), PPE_ENTRY) is None


def test_account_device_carries_meter_identifiers():
    device = account_device("100", {("energa_mobile", METER)})
    assert device["identifiers"] == {(DOMAIN, "account_100"), ("energa_mobile", METER)}


def test_object_id():
    assert object_id("100", "do_zaplaty") == "energa_obrot_100_do_zaplaty"


def test_meter_devices_best_match_first(monkeypatch):
    def device(domain, ident, model=None):
        return SimpleNamespace(identifiers={(domain, ident)}, model=model, name=None)

    by_number = device("energa_mobile", METER)
    by_model = device("energa_mobile", "99999999", f"PPE: {PPE}")
    by_ppe = device("energa_my_meter", PPE)
    unrelated = device("energa_mobile", "1")
    devices = {"energa_mobile": [by_number, unrelated, by_model], "energa_my_meter": [by_ppe]}
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [SimpleNamespace(entry_id=domain)]
        )
    )
    monkeypatch.setattr(entity.dr, "async_get", lambda _hass: None)
    monkeypatch.setattr(
        entity.dr, "async_entries_for_config_entry", lambda _registry, entry_id: devices[entry_id]
    )
    assert entity.meter_devices(hass, PPE_ENTRY) == [by_ppe, by_model, by_number]
