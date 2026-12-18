# cspell:words TSPL
"""Application-side proxy service for managing TSC MH341 label files via Print Bridge."""

from __future__ import annotations

import os
from typing import Any

from app.services.print_server import get_printer


class TscLabelManagerService:
    """Forwards TSC MH341 file list/upload/delete operations to the LAN Print Bridge."""

    @staticmethod
    def configured_ip() -> str:
        return str(os.getenv('TSC_MH341_IP') or '').strip()

    @staticmethod
    def _parse_bridge_response(response) -> tuple[bool, dict[str, Any], int]:
        if isinstance(response, tuple):
            response = response[0]
        try:
            data = response.json()
        except Exception:
            data = {'success': False, 'message': f'Nieprawidłowa odpowiedź mostka wydruku (HTTP {response.status_code}).'}
        if not isinstance(data, dict):
            data = {'success': False, 'message': 'Nieprawidłowy format odpowiedzi mostka wydruku.'}
        ok = bool(response.ok and data.get('success'))
        return ok, data, int(response.status_code)

    @classmethod
    def list_files(cls, ip: str | None = None) -> tuple[bool, dict[str, Any], int]:
        target_ip = str(ip or cls.configured_ip()).strip()
        try:
            printer = get_printer()
            resp = printer._request_bridge('GET', '/tsc/files', params={'ip': target_ip}, timeout=(3.0, 10.0))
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
            printer = get_printer()
            resp = printer._request_bridge(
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
            printer = get_printer()
            resp = printer._request_bridge(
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
