"""Local contact sources; never write to Exchange from this module."""
import hashlib
import json
import os
import tempfile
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


def save_microsoft(tenant, profile, account, raw, folders):
    if not profile or not account:
        raise ValueError('Account identity unavailable; snapshot not saved.')
    key = hashlib.sha256((tenant + ':' + profile).encode()).hexdigest()[:24]
    path = CONTACTS_DIR / 'Microsoft' / key / 'contacts.json'
    atomic_json(path, {'source':'Microsoft Graph','account':account,
                       'retrieved_at_utc':datetime.now(timezone.utc).isoformat(),
                       'contact_count':len(raw),'folders':folders,'contacts':raw})
    return path
