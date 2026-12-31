"""0.7.6 crews/searchPlayer (crew-invite player name search) regressions.

Server behaviour was live-verified before these were written: `search_name`
is the only accepted query key, `page_size` clamps at 50, and `page_offset`
is a page index clamped at 1 (two pages, which overlap). Tests are offline.
"""
import base64
from dataclasses import replace

import pytest

from csr2cdn._service_auth import PortalCredentials
from csr2cdn._service_reads import (
    ReadContractError, search_player_contract, prepare_read_contract,
    SEARCH_PLAYER_MAX_PAGE_SIZE, SEARCH_PLAYER_MAX_PAGE_OFFSET,
)
from csr2cdn.player_search import PlayerSearchResult, PlayerSearchResults
from csr2cdn.service_models import ServiceResponseError
from csr2cdn.services import CSR2Services, ServiceNetworkDisabled


def credentials():
    token = base64.b64encode(b"head|nm|12345678901|csr2|2000000000").decode()
    return PortalCredentials.from_response("12345678901", {"responseData": {
        "zynga": {"zauth": token, "zauthPidVToken": "TEST_ONLY"},
        "psk": "0" * 32, "securityHash": "1" * 32,
    }}, now=1700000000)


def _row(uid, name, **extra):
    base = {"player_uid": uid, "name": name}
    base.update(extra)
    return base


def _node(rows, *, page_size=50, page_offset=0):
    return {"app_ver": "6.8.0", "error_code": 0, "page_size": page_size,
            "page_offset": page_offset, "results": rows}


def test_contract_shape_and_operation():
    c = search_player_contract("Speed", page_size=50, page_offset=0)
    assert c.route == "crews/searchPlayer"
    assert c.request_type == 3
    assert list(c.params.items()) == [
        ("app_ver", "6.8.0"), ("search_name", "Speed"),
        ("page_size", 50), ("page_offset", 0)]
    assert SEARCH_PLAYER_MAX_PAGE_SIZE == 50 and SEARCH_PLAYER_MAX_PAGE_OFFSET == 1


@pytest.mark.parametrize("name,ps,po", [
    ("", 50, 0), ("   ", 50, 0), ("x" * 181, 50, 0),
    ("ok", 0, 0), ("ok", 51, 0), ("ok", 5000, 0), ("ok", True, 0), ("ok", 1.5, 0),
    ("ok", 50, -1), ("ok", 50, 2), ("ok", 50, 100), ("ok", 50, True),
])
def test_bounds_reject(name, ps, po):
    with pytest.raises(ReadContractError):
        search_player_contract(name, page_size=ps, page_offset=po)


def test_signing_roundtrip_and_tamper_rejected():
    c = search_player_contract("Speed", page_size=50, page_offset=1)
    signed = prepare_read_contract(credentials(), c, unix_time=1700000000, nonce=7)
    assert signed.url.endswith("/crews/searchPlayer")
    assert signed.body == (b'{"app_ver":"6.8.0","search_name":"Speed",'
                           b'"page_size":50,"page_offset":1}')
    for bad in [
        replace(c, params={**c.params, "page_size": 51}),
        replace(c, params={**c.params, "page_offset": 2}),
        replace(c, params={**c.params, "search_name": ""}),
        replace(c, params={"app_ver": "6.8.0", "name": "Speed",
                           "page_size": 50, "page_offset": 0}),
        replace(c, operation="Some unrecognized operation"),
        replace(c, request_type=5),
    ]:
        with pytest.raises(ReadContractError):
            prepare_read_contract(credentials(), bad, unix_time=1700000000)


def test_decode_fields_and_facebook_withheld():
    res = PlayerSearchResults.from_response(_node([
        _row("p1", "SpeedyG", crew_uid="c9", level=40, tier=5, player_rp=12345,
             garage_value=999, career_earning=5000, car_pp=1200, car_ep=300,
             last_log_in_time=1700000000, avatar_index=3,
             preferred_avatar_type="car", invited=False, facebook_id="FBSECRET"),
        _row("p2", "SpeedDemon", invited=True),
    ]))
    assert len(res.players) == 2
    assert res.page_size == 50 and res.page_offset == 0
    p = res.players[0]
    assert (p.player_uid, p.name, p.crew_uid, p.level, p.tier) == ("p1", "SpeedyG", "c9", 40, 5)
    assert p.player_rp == 12345 and p.invited is False
    # facebook_id is a real-world account: not a typed attribute, extras only.
    assert not hasattr(p, "facebook_id")
    assert p.extras.get("facebook_id") == "FBSECRET"
    # crewless player and bool coercion
    assert res.players[1].crew_uid is None and res.players[1].invited is True


def test_decode_empty_results_ok_and_malformed_rejected():
    assert PlayerSearchResults.from_response(_node([])).players == ()
    with pytest.raises(ServiceResponseError):
        PlayerSearchResults.from_response(_node([{"name": "no uid"}]))
    with pytest.raises(ServiceResponseError):
        PlayerSearchResults.from_response({"app_ver": "6.8.0"})  # results missing


def test_service_prepare_and_network_gate():
    svc = CSR2Services("12345678901", allow_network=False)
    c = svc.prepare_player_search("Speed", page_size=25)
    assert c.params["search_name"] == "Speed" and c.params["page_size"] == 25
    with pytest.raises(ServiceNetworkDisabled):
        svc.get_player_search_response("Speed")


def test_search_players_single_page(monkeypatch):
    svc = CSR2Services("12345678901", allow_network=False)
    seen = []

    def fake(contract):
        seen.append(contract.params)
        return _node([_row("p1", "A"), _row("p2", "B")])

    monkeypatch.setattr(svc, "_read", fake)
    res = svc.search_players("A", page_size=25)
    assert [p.player_uid for p in res.players] == ["p1", "p2"]
    assert len(seen) == 1 and seen[0]["page_offset"] == 0


def test_search_players_all_merges_two_pages_deduped(monkeypatch):
    svc = CSR2Services("12345678901", allow_network=False)
    offsets = []

    def fake(contract):
        po = contract.params["page_offset"]
        offsets.append(po)
        if po == 0:
            return _node([_row("p1", "A"), _row("p2", "B"), _row("p3", "C")], page_offset=0)
        # page 1 overlaps p3 and adds p4
        return _node([_row("p3", "C"), _row("p4", "D")], page_offset=1)

    monkeypatch.setattr(svc, "_read", fake)
    res = svc.search_players_all("x")
    assert offsets == [0, 1]
    assert [p.player_uid for p in res.players] == ["p1", "p2", "p3", "p4"]
