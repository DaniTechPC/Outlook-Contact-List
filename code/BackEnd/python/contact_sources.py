"""Load independent contact sources without touching the remote mailbox."""
import json
import uuid
from app_paths import CONTACTS_DIR
from contact_storage import load_demo
from graph_client import normalize
from phone_import import parse_vcf
from microsoft_csv import parse_csv


def configured(cfg):
    try:
        uuid.UUID(cfg['tenant_id'].strip())
        uuid.UUID(cfg['client_id'].strip())
        return bool(cfg['expected_email'].strip())
    except (KeyError, ValueError, AttributeError, TypeError):
        return False


def cache_identity(cfg):
    # Client ID is only required for authentication, not for reading an
    # already verified local snapshot of the same tenant and mailbox.
    try:
        email=cfg['expected_email'].strip().casefold()
        return (str(uuid.UUID(cfg['tenant_id'].strip())),email) if email else None
    except (KeyError, ValueError, AttributeError, TypeError):
        return None


def profile_key(cfg):
    identity=cache_identity(cfg)
    return 'mailbox:' + ':'.join(identity) if identity else 'local'


def load_microsoft(cfg):
    identity=cache_identity(cfg)
    if not identity:
        return [], None, []
    tenant,email=identity
    candidates, warnings = [], []
    for path in sorted((CONTACTS_DIR / 'Microsoft').glob('*/contacts.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('account','').strip().casefold() != email:
                continue
            if 'tenant_id' not in data:
                warnings.append('Old Microsoft snapshot: sync once to verify tenant and upgrade it.')
                continue
            if data['tenant_id'] != tenant:
                continue
            if not data.get('profile_id') or not isinstance(data['contacts'],list):
                raise ValueError('Invalid snapshot')
            contacts = [dict(normalize(c), source='microsoft') for c in data['contacts']]
            candidates.append((data,contacts))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            warnings.append('Could not read a Microsoft snapshot.')
    if not candidates:
        return [], None, warnings
    # Don't combine distinct Microsoft identities even if their UPN is the same.
    if len({d['profile_id'] for d,_ in candidates}) > 1:
        return [], None, warnings + ['Multiple Microsoft identities match; reconnect to verify account.']
    data, contacts = max(candidates,key=lambda x:x[0].get('retrieved_at_utc',''))
    return contacts, data['profile_id'], warnings


def local_imports():
    result, counts, warnings = [], {}, []
    for folder, source in [('Phone','phone'), ('GoogleContacts','google')]:
        paths = sorted((CONTACTS_DIR / folder).glob('*'))
        counts[source] = 0
        for path in paths:
            if not path.is_file() or path.suffix.lower() != '.vcf':
                continue
            try:
                items = parse_vcf(path, source)
                result.extend(dict(c, source=source) for c in items)
                counts[source] += len(items)
            except (OSError, ValueError) as exc:
                warnings.append(f'{folder}/{path.name}: {exc}')
    # Root-level CSVs are explicitly local imports, shared between profiles
    # like VCFs. Never scan account-specific Graph snapshot subdirectories.
    for path in sorted((CONTACTS_DIR / 'Microsoft').glob('*')):
        if not path.is_file() or path.suffix.lower() != '.csv':
            continue
        try:
            items = parse_csv(path)
            result.extend(items)
            counts['microsoft_csv'] = counts.get('microsoft_csv', 0) + len(items)
        except (OSError, ValueError) as exc:
            warnings.append(f'Microsoft/{path.name}: {exc}')
    return result, counts, warnings


def load_sources(cfg, live=None):
    # A successful Graph fetch supplies its verified identity directly.
    if live is None:
        microsoft, old_profile, warnings = load_microsoft(cfg)
    else:
        microsoft, old_profile, _ = live
        microsoft = [dict(c, source='microsoft') for c in microsoft]
        warnings = []
    local, counts, errors = local_imports()
    warnings.extend(errors)
    counts['microsoft'] = len(microsoft)
    contacts = microsoft + local
    # Do not mix demo records into a real mailbox or a real import.
    demo = not cache_identity(cfg) and not configured(cfg) and not contacts and not warnings and not any(
        p.is_file() and p.suffix.lower()==suffix
        for folder,suffix in (('Phone','.vcf'),('GoogleContacts','.vcf'),('Microsoft','.csv'))
        for p in (CONTACTS_DIR / folder).glob('*'))
    if demo:
        contacts = [dict(c, source='demo') for c in load_demo()]
    contacts = sorted({c['id']:c for c in contacts}.values(),key=lambda c:c['name'].casefold())
    return contacts, demo, ('demo' if demo else profile_key(cfg)), old_profile, counts, warnings


def last_sync(cfg):
    identity=cache_identity(cfg)
    if not identity: return None
    from datetime import datetime
    tenant,email=identity
    dates = []
    identities = set()
    for path in (CONTACTS_DIR/'Microsoft').glob('*/contacts.json'):
        try:
            d = json.loads(path.read_text(encoding='utf-8'))
            if d.get('account','').strip().casefold()==email and d.get('tenant_id')==tenant and d.get('profile_id') and isinstance(d.get('contacts'),list):
                # Reject malformed snapshots before reporting a successful sync.
                for c in d['contacts']: normalize(c)
                identities.add(d['profile_id'])
                dates.append(datetime.fromisoformat(d['retrieved_at_utc']).astimezone())
        except (OSError,ValueError,KeyError,TypeError,AttributeError): pass
    return max(dates) if dates and len(identities)==1 else None
