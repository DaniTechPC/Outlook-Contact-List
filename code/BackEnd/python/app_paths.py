"""Resolve writable external paths in source and frozen builds."""
import os
import sys
import json
from pathlib import Path

PROJECT_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
                else Path(__file__).resolve().parents[3])
CONFIG_DIR = PROJECT_ROOT / 'configuration'
CONFIG_FILE = CONFIG_DIR / 'microsoft_sync.json'
CONTACTS_DIR = PROJECT_ROOT / '@Contacts'
FAVORITES_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'RandallContacts'
DEFAULT_CONFIG = {'tenant_id':'YOUR-TENANT-ID','client_id':'YOUR-APPLICATION-CLIENT-ID',
                  'expected_email':'','user_alias':'','refresh_seconds':120}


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


def load_config():
    cfg = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
    seconds = cfg.get('refresh_seconds', 120)
    if type(seconds) is not int or not 30 <= seconds <= 86400:
        raise ValueError('refresh_seconds must be an integer between 30 and 86400.')
    if not isinstance(cfg.get('user_alias', ''), str):
        raise ValueError('user_alias must be a string.')
    return cfg
