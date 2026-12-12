import sys

import pytest

from windows_agent.token_vault import TokenVault


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI integration")
def test_dpapi_round_trip_and_corrupt_token(tmp_path):
    vault = TokenVault(tmp_path / "session.dpapi")
    token = "opaque-session-token-юникод"
    vault.save(token)
    assert token.encode() not in vault.path.read_bytes()
    assert vault.load() == token
    vault.path.write_bytes(b"corrupt")
    assert vault.load() is None
    assert not vault.path.exists()
    vault.save(token)
    vault.save(None)
    assert vault.load() is None
