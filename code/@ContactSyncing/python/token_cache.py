"""Windows-user-protected MSAL cache; never fall back to plaintext."""
import hashlib
import os
from app_paths import FAVORITES_DIR


def make_cache(tenant, client, email):
    if os.name != 'nt':
        return None  # non-Windows development: session-only
    from msal_extensions import FilePersistenceWithDataProtection, PersistedTokenCache
    key = hashlib.sha256((tenant + ':' + client + ':' + email).encode()).hexdigest()
    folder = FAVORITES_DIR / 'Authentication'
    folder.mkdir(parents=True, exist_ok=True)
    persistence = FilePersistenceWithDataProtection(str(folder / (key + '.bin')))
    return PersistedTokenCache(persistence)
