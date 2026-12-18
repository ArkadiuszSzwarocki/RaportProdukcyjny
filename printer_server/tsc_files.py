# cspell:words TSPL EZD
"""TSC MH341 printer file management over HTTP (read) and TSPL2 TCP:9100 (upload/delete)."""

from __future__ import annotations

import re
import socket
import unicodedata
from typing import Any
from urllib.request import urlopen

PROTECTED_FILENAMES = {'MENU.MMF', 'LOGO.LCD'}
ALLOWED_STORAGES = {
    'CARD': 'E',
    'FLASH': 'F',
    'DRAM': '',
}
ALLOWED_EXTENSIONS = {'.BAS', '.MMF', '.BMP', '.PCX', '.TXT', '.PRN', '.FNT'}
MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB

_POLISH_MAP = str.maketrans({
    'ą': 'a', 'ć': 'c', 'ę': 'e', 'ł': 'l', 'ń': 'n', 'ó': 'o', 'ś': 's', 'ź': 'z', 'ż': 'z',
    'Ą': 'A', 'Ć': 'C', 'Ę': 'E', 'Ł': 'L', 'Ń': 'N', 'Ó': 'O', 'Ś': 'S', 'Ź': 'Z', 'Ż': 'Z',
})


def is_protected_file(storage: str, filename: str) -> bool:
    """Return True if a file is protected and must never be deleted or overwritten."""
    if str(storage or '').strip().upper() == 'SYSTEM':
        return True
    return str(filename or '').strip().upper() in PROTECTED_FILENAMES


def sanitize_tsc_filename(raw_name: str) -> str:
    """Normalize an uploaded filename to safe uppercase ASCII for TSC memory."""
    base = str(raw_name or '').replace('\\', '/').split('/')[-1].strip()
    if not base:
        raise ValueError('Brak nazwy pliku.')

    base = base.translate(_POLISH_MAP)
    base = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode('ascii')

    if '.' in base:
        stem, ext = base.rsplit('.', 1)
        ext = '.' + re.sub(r'[^A-Za-z0-9]', '', ext).upper()
    else:
        stem, ext = base, '.BAS'

    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f'Niedozwolone rozszerzenie pliku ({ext}). Dozwolone: {", ".join(sorted(ALLOWED_EXTENSIONS))}.')

    stem = re.sub(r'[^A-Za-z0-9_-]+', '_', stem).strip('_-').upper()
    if not stem:
        raise ValueError('Nazwa pliku musi zawierać litery lub cyfry.')

    stem = stem[:28]
    clean = f'{stem}{ext}'
    if clean in PROTECTED_FILENAMES:
        raise ValueError(f'Plik systemowy {clean} jest chroniony i nie może zostać nadpisany.')
    return clean


def _validate_storage(storage: str) -> tuple[str, str]:
    key = str(storage or 'CARD').strip().upper()
    if key not in ALLOWED_STORAGES:
        raise ValueError('Dozwolone pamięci drukarki: CARD, FLASH, DRAM.')
    return key, ALLOWED_STORAGES[key]


def _parse_tsc_web_html(html: str) -> dict[str, Any]:
    """Parse TSC MH341 web 'Printer File' page into structured sections."""
    sections: dict[str, list[dict[str, Any]]] = {
        'DRAM': [],
        'FLASH': [],
        'CARD': [],
        'SYSTEM': [],
    }
    info: dict[str, str] = {}

    ver_m = re.search(r'Version\s*:\s*</td>\s*<td[^>]*>(.*?)</td>', html, re.I | re.S)
    if ver_m:
        info['version'] = re.sub(r'<[^>]+>', '', ver_m.group(1)).strip()
    ser_m = re.search(r'Serial\s*No\s*:\s*</td>\s*<td[^>]*>(.*?)</td>', html, re.I | re.S)
    if ser_m:
        info['serial'] = re.sub(r'<[^>]+>', '', ser_m.group(1)).strip()

    # Locate each "<STORAGE> Device :" block
    markers = list(re.finditer(r'(DRAM|FLASH|CARD|SYSTEM)\s+Device\s*:', html, re.I))
    for idx, match in enumerate(markers):
        storage = match.group(1).upper()
        start = match.end()
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(html)
        chunk = html[start:end]

        # Extract innermost rows containing filename and "<N> KB" / "<N> B"
        row_matches = re.findall(r'<tr[^>]*>((?:(?!<tr\b).)*?)</tr>', chunk, re.I | re.S)
        seen: set[str] = set()
        for row_html in row_matches:
            cells = [
                re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', c)).strip()
                for c in re.findall(r'<td[^>]*>(.*?)</td>', row_html, re.I | re.S)
            ]
            cells = [c for c in cells if c and c.lower() != 'format']
            if len(cells) < 2:
                continue
            size_idx = next((i for i, c in enumerate(cells) if re.search(r'\b\d+\s*(?:KB|MB|B)\b', c, re.I)), None)
            if size_idx is not None and size_idx > 0:
                fname = cells[size_idx - 1].strip()
                size_txt = cells[size_idx].strip()
            else:
                unit_idx = next(
                    (
                        i
                        for i in range(2, len(cells))
                        if re.fullmatch(r'(?:KB|MB|B)', cells[i], re.I) and re.fullmatch(r'\d+', cells[i - 1])
                    ),
                    None,
                )
                if unit_idx is None:
                    continue
                fname = cells[unit_idx - 2].strip()
                size_txt = f"{cells[unit_idx - 1]} {cells[unit_idx].upper()}"
            if not fname or fname in seen or fname.lower().startswith('upload file'):
                continue
            seen.add(fname)
            sections[storage].append({
                'name': fname,
                'size': size_txt,
                'storage': storage,
                'protected': is_protected_file(storage, fname),
            })

    return {
        'info': info,
        'sections': sections,
        'source': 'http',
    }


def _query_tspl_flash_files(ip: str, port: int = 9100, timeout: float = 3.0) -> dict[str, Any]:
    """Fallback read-only TSPL2 query (~!F) returning FLASH filenames without printing."""
    sections: dict[str, list[dict[str, Any]]] = {
        'DRAM': [],
        'FLASH': [],
        'CARD': [],
        'SYSTEM': [],
    }
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect((ip, port))
        sock.sendall(b'~!F\r\n')
        chunks = []
        sock.settimeout(1.0)
        try:
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        except socket.timeout:
            pass
    raw = b''.join(chunks).decode('latin1', errors='replace')
    for line in raw.splitlines():
        name = line.strip()
        if not name or name.upper().startswith('END') or name.upper().startswith('FLASH'):
            continue
        sections['FLASH'].append({
            'name': name,
            'size': '',
            'storage': 'FLASH',
            'protected': is_protected_file('FLASH', name),
        })
    return {'info': {}, 'sections': sections, 'source': 'tspl'}


def _http_get_lenient(ip: str, path: str, timeout: float = 4.0) -> str:
    """Fetch a TSC MH341 web page, tolerating HTTP/0.9 responses without a status line."""
    try:
        with urlopen(f'http://{ip}{path}', timeout=timeout) as resp:
            return resp.read(512 * 1024).decode('latin1', errors='replace')
    except Exception:
        with socket.create_connection((ip, 80), timeout=timeout) as sock:
            sock.settimeout(timeout)
            req = f'GET {path} HTTP/1.0\r\nHost: {ip}\r\nConnection: close\r\n\r\n'.encode('ascii')
            sock.sendall(req)
            chunks = []
            total = 0
            while total < 512 * 1024:
                data = sock.recv(8192)
                if not data:
                    break
                chunks.append(data)
                total += len(data)
        raw = b''.join(chunks)
        if b'\r\n\r\n' in raw and raw[:5].upper() == b'HTTP/':
            raw = raw.split(b'\r\n\r\n', 1)[1]
        return raw.decode('latin1', errors='replace')


def list_files(ip: str, timeout: float = 4.0) -> dict[str, Any]:
    """List files stored on TSC MH341 printer without printing any label."""
    last_err = None
    for path in ('/cgi-bin/file.cgi', '/file.htm', '/File.htm', '/'):
        try:
            html = _http_get_lenient(ip, path, timeout=timeout)
            if re.search(r'(DRAM|FLASH|CARD|SYSTEM)\s+Device\s*:', html, re.I):
                parsed = _parse_tsc_web_html(html)
                if not parsed.get('info'):
                    try:
                        title_html = _http_get_lenient(ip, '/title.asp', timeout=min(timeout, 2.5))
                        title_parsed = _parse_tsc_web_html(title_html)
                        if title_parsed.get('info'):
                            parsed['info'] = title_parsed['info']
                    except Exception:
                        pass
                parsed['ip'] = ip
                return parsed
        except Exception as exc:
            last_err = exc

    try:
        fallback = _query_tspl_flash_files(ip, timeout=timeout)
        fallback['ip'] = ip
        return fallback
    except Exception as exc:
        raise RuntimeError(f'Nie udało się połączyć z drukarką TSC {ip}: {last_err or exc}') from exc


def build_download_command(storage: str, filename: str, content: bytes) -> bytes:
    """Build TSPL2 DOWNLOAD command bytes for uploading a file to TSC memory."""
    storage_key, prefix = _validate_storage(storage)
    clean_name = sanitize_tsc_filename(filename)
    if not content:
        raise ValueError('Plik jest pusty.')
    if len(content) > MAX_FILE_BYTES:
        raise ValueError('Plik przekracza maksymalny rozmiar 5 MB.')

    target = f'{prefix},"{clean_name}"' if prefix else f'"{clean_name}"'
    header = f'DOWNLOAD {target},{len(content)},'.encode('ascii')
    return header + content + b'\r\n'


def build_kill_command(storage: str, filename: str) -> bytes:
    """Build TSPL2 KILL command bytes for deleting a file from TSC memory."""
    storage_key, prefix = _validate_storage(storage)
    clean_name = str(filename or '').strip()
    if not clean_name:
        raise ValueError('Brak nazwy pliku do usunięcia.')
    if any(ch in clean_name for ch in ('"', '\r', '\n', '\x00')):
        raise ValueError('Nieprawidłowa nazwa pliku.')
    if is_protected_file(storage_key, clean_name):
        raise ValueError(f'Plik systemowy {clean_name} jest chroniony i nie może zostać usunięty.')

    target = f'{prefix},"{clean_name}"' if prefix else f'"{clean_name}"'
    return f'KILL {target}\r\n'.encode('latin1', errors='ignore')


def upload_file(ip: str, storage: str, filename: str, content: bytes, port: int = 9100, timeout: float = 10.0) -> dict[str, Any]:
    """Upload a label file to TSC MH341 memory via TSPL2 TCP:9100."""
    storage_key, _ = _validate_storage(storage)
    clean_name = sanitize_tsc_filename(filename)
    payload = build_download_command(storage_key, clean_name, content)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect((ip, port))
        sock.sendall(payload)

    return {
        'ip': ip,
        'storage': storage_key,
        'filename': clean_name,
        'size': len(content),
    }


def delete_file(ip: str, storage: str, filename: str, port: int = 9100, timeout: float = 6.0) -> dict[str, Any]:
    """Delete a label file from TSC MH341 memory via TSPL2 TCP:9100."""
    storage_key, _ = _validate_storage(storage)
    payload = build_kill_command(storage_key, filename)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect((ip, port))
        sock.sendall(payload)

    return {
        'ip': ip,
        'storage': storage_key,
        'filename': str(filename).strip(),
    }
