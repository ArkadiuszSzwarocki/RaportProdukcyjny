# cspell:words TSPL
"""Application-side proxy service for managing TSC MH341 label files via Print Bridge."""

from __future__ import annotations

import json
import os
from typing import Any

import requests

from app.services.print_server import get_printer

_RUNTIME_CONFIG_PATH = os.path.join('config', 'tsc_bridge.json')


def _load_runtime_config() -> dict[str, Any]:
    """Optional mounted JSON config (config/tsc_bridge.json) for QNAP without recreating containers."""
    try:
        if os.path.isfile(_RUNTIME_CONFIG_PATH):
            with open(_RUNTIME_CONFIG_PATH, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


class TscLabelManagerService:
    """Forwards TSC MH341 file list/upload/delete operations to the LAN Print Bridge."""

    @staticmethod
    def configured_ip() -> str:
        env_ip = str(os.getenv('TSC_MH341_IP') or '').strip()
        if env_ip:
            return env_ip
        return str(_load_runtime_config().get('TSC_MH341_IP') or '').strip()

    @staticmethod
    def _bridge_request(method: str, path: str, **kwargs):
        cfg = _load_runtime_config()
        override_url = str(cfg.get('PRINTER_BRIDGE_URL') or '').strip().rstrip('/')
        override_token = str(cfg.get('PRINTER_BRIDGE_TOKEN') or '').strip()
        if override_url:
            headers = dict(kwargs.pop('headers', {}) or {})
            if override_token:
                headers['Authorization'] = f'Bearer {override_token}'
            normalized_path = '/' + str(path or '').lstrip('/')
            return requests.request(
                method=method,
                url=f'{override_url}{normalized_path}',
                headers=headers,
                allow_redirects=False,
                **kwargs,
            )
        return get_printer()._request_bridge(method, path, **kwargs)

    @staticmethod
    def _parse_bridge_response(response) -> tuple[bool, dict[str, Any], int]:
        if isinstance(response, tuple):
            response = response[0]
        raw_status = int(response.status_code)
        try:
            data = response.json()
        except Exception:
            data = {'success': False, 'message': f'Nieprawidłowa odpowiedź mostka wydruku (HTTP {raw_status}).'}
        if not isinstance(data, dict):
            data = {'success': False, 'message': 'Nieprawidłowy format odpowiedzi mostka wydruku.'}
        if raw_status in (401, 403):
            # Never forward upstream Print Bridge 401/403 to the browser, or session_guard.js
            # treats it as an expired login session and redirects to /login -> /agro/scanner/ui.
            data = {
                'success': False,
                'message': (
                    f'Błąd autoryzacji Print Bridge (HTTP {raw_status}). '
                    'Sprawdź, czy PRINTER_BRIDGE_TOKEN w config/tsc_bridge.json lub zmiennych środowiskowych '
                    'jest identyczny jak na serwerze Print Bridge.'
                ),
            }
            return False, data, 502
        ok = bool(response.ok and data.get('success'))
        return ok, data, raw_status

    @classmethod
    def list_files(cls, ip: str | None = None) -> tuple[bool, dict[str, Any], int]:
        target_ip = str(ip or cls.configured_ip()).strip()
        try:
            resp = cls._bridge_request('GET', '/tsc/files', params={'ip': target_ip}, timeout=(3.0, 10.0))
            return cls._parse_bridge_response(resp)
        except Exception as exc:
            return False, {
                'success': False,
                'message': f'Brak połączenia z lokalnym Print Bridge (mostkiem sieciowym do {target_ip}): {exc}',
                'ip': target_ip,
            }, 502

    @classmethod
    def upload_file(cls, storage: str, filename: str, content: bytes, ip: str | None = None) -> tuple[bool, dict[str, Any], int]:
        target_ip = str(ip or cls.configured_ip()).strip()
        try:
            resp = cls._bridge_request(
                'POST',
                '/tsc/files/upload',
                data={'storage': storage, 'filename': filename, 'ip': target_ip},
                files={'file': (filename, content, 'application/octet-stream')},
                timeout=(3.0, 20.0),
            )
            return cls._parse_bridge_response(resp)
        except Exception as exc:
            return False, {
                'success': False,
                'message': f'Nie udało się wysłać pliku przez Print Bridge ({target_ip}): {exc}',
                'ip': target_ip,
            }, 502

    @classmethod
    def delete_file(cls, storage: str, filename: str, ip: str | None = None) -> tuple[bool, dict[str, Any], int]:
        target_ip = str(ip or cls.configured_ip()).strip()
        try:
            resp = cls._bridge_request(
                'POST',
                '/tsc/files/delete',
                json={'storage': storage, 'filename': filename, 'ip': target_ip},
                timeout=(3.0, 12.0),
            )
            return cls._parse_bridge_response(resp)
        except Exception as exc:
            return False, {
                'success': False,
                'message': f'Nie udało się usunąć pliku przez Print Bridge ({target_ip}): {exc}',
                'ip': target_ip,
            }, 502
