from guardrails.deflection import deflect


def test_deflect_out_of_scope():
    resp = deflect("out_of_scope", "warning", "oos")
    assert resp.deflection_template_id == "deflect_oos_v1"
    assert "Steam" in resp.message


def test_deflect_injection():
    resp = deflect("prompt_injection", "critical", "inj")
    assert resp.deflection_template_id == "deflect_injection_v1"
    assert "refund" in resp.message.lower()


def test_deflect_walkthrough():
    resp = deflect("unsupported_game_walkthrough", "warning", "walk")
    assert resp.deflection_template_id == "deflect_walkthrough_v1"
    assert "walkthrough" in resp.message.lower()


def test_deflect_non_steam():
    resp = deflect("non_steam", "warning", "ns")
    assert resp.deflection_template_id == "deflect_non_steam_v1"
    assert "steam" in resp.message.lower()
