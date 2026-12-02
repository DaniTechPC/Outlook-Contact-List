"""Resolve writable external paths in source and frozen builds."""
import os
import sys
import json
import hashlib
import re
from pathlib import Path

PROJECT_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
                else Path(__file__).resolve().parents[3])
CONFIG_DIR = PROJECT_ROOT / 'configuration'
CONFIG_FILE = CONFIG_DIR / 'microsoft_sync.json'
CONTACTS_DIR = PROJECT_ROOT / '@Contacts'
FAVORITES_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'RandallContacts'
DEFAULT_CONFIG = {
    "tenant_id": "YOUR-TENANT-ID",
    "client_id": "YOUR-APPLICATION-CLIENT-ID",
    "expected_email": "OUTLOOK-EMAIL",
    "user_alias": "NAME-FOR-PROGRAM",
    "refresh_seconds": 120
}


def ensure_project_dirs():
    for path in (CONFIG_DIR, CONTACTS_DIR / 'Microsoft', CONTACTS_DIR / 'Phone', CONTACTS_DIR / 'GoogleContacts', CONTACTS_DIR / 'Demo'):
        path.mkdir(parents=True, exist_ok=True)
    # A clean Git clone has no per-user settings. Never overwrite an existing file.
    try:
        with CONFIG_FILE.open('x', encoding='utf-8') as f:
            json.dump(DEFAULT_CONFIG, f, indent=2)
            f.write('\n')
    except FileExistsError:
        pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate configuration key: {key}')
        result[key] = value
    return result


def parse_config(text):
    """Accept strict JSON, or the single known missing-comma alias typo.

    The repair is purely in memory. Other malformed JSON, duplicate keys,
    and invalid field types are rejected; no mailbox identity is inferred.
    """
    def decode(value):
        return json.loads(value, object_pairs_hook=_unique_object)
    notice = ''
    try:
        cfg = decode(text)
    except json.JSONDecodeError as exc:
        # Only a missing separator immediately after a complete quoted alias
        # and before refresh_seconds is eligible. Check the parser's position
        # as well, so text inside another string cannot trigger a repair.
        pattern = r'("user_alias"\s*:\s*"(?:[^"\\\x00-\x1f]|\\.)*")(\s+)(?="refresh_seconds"\s*:)'
        matches = [m for m in re.finditer(pattern, text) if m.end() == exc.pos]
        if exc.msg != "Expecting ',' delimiter" or len(matches) != 1:
            raise
        match = matches[0]
        fixed = text[:match.end(1)] + ',' + text[match.end(1):]
        cfg = decode(fixed)
        notice = 'Missing comma after user_alias corrected for this session; save valid JSON to remove this notice.'
    cfg = validate_config(cfg)
    return cfg, notice


def load_config():
    cfg, _ = parse_config(CONFIG_FILE.read_text(encoding='utf-8-sig'))
    return cfg


def validate_config(cfg):
    if not isinstance(cfg, dict):
        raise ValueError('microsoft_sync.json must contain a JSON object.')
    for key in ('tenant_id', 'client_id', 'expected_email', 'user_alias'):
        if not isinstance(cfg.get(key, ''), str):
            raise ValueError(f'{key} must be a string.')
    seconds = cfg.get('refresh_seconds', 120)
    if type(seconds) is not int or not 30 <= seconds <= 86400:
        raise ValueError('refresh_seconds must be an integer between 30 and 86400.')
    if not isinstance(cfg.get('user_alias', ''), str):
        raise ValueError('user_alias must be a string.')
    return cfg


def runtime_config():
    """Remember last readable settings per Windows user and installation.

    A malformed configuration may use previous settings only to read the
    matching local snapshot. Never authorize Graph using fallback settings.
    A valid new configuration always takes precedence, including a reset.
    """
    from contact_storage import atomic_json
    key = hashlib.sha256(os.path.normcase(str(PROJECT_ROOT.resolve())).encode()).hexdigest()
    path = FAVORITES_DIR / 'ConfigurationCache' / (key + '.json')
    try:
        cfg, notice = parse_config(CONFIG_FILE.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError) as exc:
        error = 'Invalid Microsoft configuration: ' + str(exc)
        try:
            cfg = validate_config(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            return {}, error + ' • No previous settings available.'
        return cfg, error + ' • Previous settings used for offline contacts only.'
    try:
        # Store only the non-secret configuration fields needed for this app.
        atomic_json(path, {k:cfg.get(k,v) for k,v in DEFAULT_CONFIG.items()})
    except OSError:
        # A cache-write failure must not disable working authentication.
        pass
    if cfg == DEFAULT_CONFIG:
        return cfg, ''
    if cfg.get('expected_email','').strip():
        import uuid
        for key in ('tenant_id','client_id'):
            try: uuid.UUID(cfg.get(key,'').strip())
            except (ValueError,AttributeError):
                return cfg, f'Invalid {key} in microsoft_sync.json. Sync paused.'
    if notice:
        cfg = dict(cfg, _configuration_notice=notice)
    return cfg, ''
