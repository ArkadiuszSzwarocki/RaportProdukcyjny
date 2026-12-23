# cspell:words TSPL EZD
"""Unit tests for TSC MH341 label file manager (bridge TSPL/HTTP + Flask ACL)."""
from unittest.mock import patch
import pytest
from flask import Blueprint, Flask

from printer_server.tsc_files import (
    _parse_tsc_web_html,
    build_download_command,
    build_kill_command,
    sanitize_tsc_filename,
)
from app.blueprints.admin.tsc_labels import register_tsc_label_routes


def test_sanitize_tsc_filename_normalizes_polish_and_spaces():
    assert sanitize_tsc_filename('Mąka żółta 25kg.bas') == 'MAKA_ZOLTA_25KG.BAS'
    assert sanitize_tsc_filename('MILDY_LA.BAS') == 'MILDY_LA.BAS'
    with pytest.raises(ValueError, match='chroniony'):
        sanitize_tsc_filename('MENU.MMF')
    with pytest.raises(ValueError, match='Niedozwolone rozszerzenie'):
        sanitize_tsc_filename('script.exe')


def test_build_download_and_kill_commands():
    dl = build_download_command('CARD', 'MILDY_LA.BAS', b'PRINT 1\r\n')
    assert dl == b'DOWNLOAD E,"MILDY_LA.BAS",9,PRINT 1\r\n\r\n'

    kill_card = build_kill_command('CARD', 'MILDY_LA.BAS')
    assert kill_card == b'KILL E,"MILDY_LA.BAS"\r\n'

    kill_flash = build_kill_command('FLASH', 'OLD_LABEL.BAS')
    assert kill_flash == b'KILL F,"OLD_LABEL.BAS"\r\n'

    with pytest.raises(ValueError, match='chroniony'):
        build_kill_command('FLASH', 'MENU.MMF')
    with pytest.raises(ValueError, match='Dozwolone pamięci'):
        build_kill_command('SYSTEM', 'LOGO.LCD')
    with pytest.raises(ValueError, match='Nieprawidłowa nazwa'):
        build_kill_command('CARD', 'BAD"NAME.BAS')


def test_parse_tsc_web_html_extracts_all_devices():
    sample_html = """
    <table>
      <tr><td>Version :</td><td>MH341 Version A2.15.007 EZD</td></tr>
      <tr><td>Serial No :</td><td>MH221230303</td></tr>
    </table>
    <table>
      <tr><td>DRAM Device :</td><td><button>Format</button></td></tr>
      <tr><td>FLASH Device :</td><td><table>
        <tr><td>MENU.MMF</td><td>1 KB</td></tr>
        <tr><td>TEST_LABEL.BAS</td><td>71 KB</td></tr>
      </table></td></tr>
      <tr><td>CARD Device :</td><td><table>
        <tr><td><a>MILDY_LA.BAS</a></td><td>221 KB</td></tr>
        <tr><td><a>MILDY_SI.BAS</a></td><td>250 KB</td></tr>
      </table></td></tr>
      <tr><td>SYSTEM Device :</td><td><table>
        <tr><td>LOGO.LCD</td><td>68 KB</td></tr>
      </table></td></tr>
    </table>
    """
    parsed = _parse_tsc_web_html(sample_html)
    assert parsed['info']['version'] == 'MH341 Version A2.15.007 EZD'
    assert parsed['info']['serial'] == 'MH221230303'
    assert [f['name'] for f in parsed['sections']['CARD']] == ['MILDY_LA.BAS', 'MILDY_SI.BAS']
    assert parsed['sections']['CARD'][0]['protected'] is False
    flash_map = {f['name']: f for f in parsed['sections']['FLASH']}
    assert flash_map['MENU.MMF']['protected'] is True
    assert flash_map['TEST_LABEL.BAS']['protected'] is False
    assert parsed['sections']['SYSTEM'][0]['protected'] is True


@pytest.mark.parametrize('role, expected_status', [
    ('planista', 200),
    ('lider', 200),
    ('lider_agro', 200),
    ('admin', 200),
    ('masteradmin', 200),
    ('pracownik', 403),
    ('magazynier', 403),
    ('laborant', 403),
])
def test_tsc_api_role_access_control(role, expected_status):
    app = Flask(__name__)
    app.secret_key = 'tsc-acl-test'
    bp = Blueprint('admin', __name__)
    register_tsc_label_routes(bp)
    app.register_blueprint(bp)
    client = app.test_client()

    with client.session_transaction() as state:
        state.update(zalogowany=True, login='tester', rola=role)

    with patch(
        'app.blueprints.admin.tsc_labels.TscLabelManagerService.list_files',
        return_value=(True, {'success': True, 'sections': {'CARD': [], 'FLASH': [], 'DRAM': [], 'SYSTEM': []}}, 200),
    ):
        resp = client.get('/api/tsc-etykiety/files')
    assert resp.status_code == expected_status


def test_bridge_401_is_remapped_to_502_so_session_guard_does_not_redirect():
    from types import SimpleNamespace
    from app.services.tsc_label_manager_service import TscLabelManagerService

    fake_resp = SimpleNamespace(
        status_code=401,
        ok=False,
        json=lambda: {'success': False, 'message': 'Unauthorized'},
    )
    ok, data, status = TscLabelManagerService._parse_bridge_response((fake_resp, 'http://bridge:3001'))
    assert ok is False
    assert status == 502
    assert 'PRINTER_BRIDGE_TOKEN' in data['message']
