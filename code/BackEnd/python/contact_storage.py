"""Local contact sources; never write to Exchange from this module."""
import hashlib
import json
import os
import tempfile
import re
from datetime import datetime, timezone
from pathlib import Path
from app_paths import CONTACTS_DIR


def load_demo():
    path = CONTACTS_DIR / 'Demo' / 'contacts.json'
    if not path.exists():
        return []
    contacts = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(contacts, list):
        raise ValueError('Demo contacts must be a JSON array.')
    for c in contacts:
        if not isinstance(c, dict) or not all(k in c for k in ('id','name','company','phones','email')):
            raise ValueError('Invalid demo contact record.')
        if not all(isinstance(c[k], str) for k in ('id','name','company','email')) or not isinstance(c['phones'],list) or not all(isinstance(x,str) for x in c['phones']):
            raise ValueError('Invalid demo contact field.')
    return contacts


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.sync-', suffix='.tmp', delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def alias_folder(alias, fallback):
    # Preserve ordinary spaces, dashes and Unicode. Windows reserved names and
    # path separators cannot be used literally; the display alias is unchanged.
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', alias).strip().rstrip('. ')
    if not name or name in ('.','..'):
        return fallback
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', name, re.I):
        name = '_' + name
    if len(name.encode('utf-16-le')) > 160:
        while len(name.encode('utf-16-le')) > 140:
            name = name[:-1]
        name = name.rstrip('. ') + '-' + fallback[:8]
    return name


def save_microsoft(tenant, profile, account, raw, folders, alias=''):
    if not profile or not account:
        raise ValueError('Account identity unavailable; snapshot not saved.')
    key = hashlib.sha256((tenant + ':' + profile).encode()).hexdigest()[:24]
    base = CONTACTS_DIR / 'Microsoft'
    name = alias_folder(alias, key)
    def same_identity(path):
        try:
            d = json.loads(path.read_text(encoding='utf-8'))
            return d.get('tenant_id') == tenant and d.get('profile_id') == profile and d.get('account','').casefold() == account.casefold()
        except (OSError, ValueError, AttributeError):
            return False
    # Don't overwrite another account's data or an unknown existing folder.
    path = base / name / 'contacts.json'
    if path.parent.exists() and not same_identity(path):
        path = base / (name + '-' + key) / 'contacts.json'
    if path.parent.exists() and not same_identity(path):
        raise ValueError('Microsoft alias folder is occupied by an unrelated or unreadable snapshot.')
    atomic_json(path, {'source':'Microsoft Graph','account':account,
                       'tenant_id':tenant,'profile_id':profile,
                       'user_alias':alias,'retrieved_at_utc':datetime.now(timezone.utc).isoformat(),
                       'contact_count':len(raw),'folders':folders,'contacts':raw})
    # Only after a complete replacement succeeds, remove older snapshots for
    # this exact identity. Leave folders with other files intact.
    for old in base.glob('*/contacts.json'):
        if old.resolve() != path.resolve() and same_identity(old):
            try:
                previous = json.loads(old.read_text(encoding='utf-8'))
                previous_name = alias_folder(previous.get('user_alias',''), key)
                if old.parent.name.casefold() not in (key.casefold(), previous_name.casefold(), (previous_name+'-'+key).casefold()):
                    continue  # don't remove manually copied backups
                old.unlink()
                if not any(old.parent.iterdir()): old.parent.rmdir()
            except (OSError, ValueError, TypeError):
                pass
    return path
