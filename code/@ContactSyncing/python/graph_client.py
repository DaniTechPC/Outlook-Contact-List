"""Read-only Microsoft Graph pilot with a protected Windows token cache."""
from urllib.parse import urlparse, quote

BASE = 'https://graph.microsoft.com/v1.0'

def normalize(raw):
    phones = [*(raw.get('businessPhones') or []), raw.get('mobilePhone'), *(raw.get('homePhones') or [])]
    labels = {}
    for label, values in [('Business', raw.get('businessPhones') or []), ('Mobile', [raw.get('mobilePhone')]), ('Home', raw.get('homePhones') or [])]:
        for phone in values:
            if phone: labels.setdefault(phone, []).append(label)
    return {'phone_labels': labels, 'id': raw['id'], 'name': raw.get('displayName') or '(Unnamed contact)',
            'first_name': raw.get('givenName') or '', 'last_name': raw.get('surname') or '',
            'quick_name': ' '.join(filter(None,(raw.get('givenName'),raw.get('surname')))),
            'company': raw.get('companyName') or '', 'phones': list(dict.fromkeys(p for p in phones if p)),
            'email': ', '.join(e.get('address','') for e in (raw.get('emailAddresses') or []) if e.get('address'))}

class Graph:
    def __init__(self, tenant, client, expected_email="", user_alias=""):
        import msal
        import uuid
        try:
            tenant = str(uuid.UUID(tenant.strip()))
        except (ValueError, AttributeError):
            raise ValueError('Invalid tenant_id in microsoft_sync.json.') from None
        try:
            client = str(uuid.UUID(client.strip()))
        except (ValueError, AttributeError):
            raise ValueError('Invalid client_id in microsoft_sync.json.') from None
        self.tenant = tenant
        self.user_alias = user_alias
        self.expected_email = expected_email.strip().casefold()
        if not self.expected_email:
            raise ValueError('Set expected_email before connecting Microsoft 365.')
        from token_cache import make_cache
        cache = make_cache(tenant, client, self.expected_email)
        self.app = msal.PublicClientApplication(client, authority='https://login.microsoftonline.com/'+tenant, token_cache=cache)
        self.account = None
        self.last_path = None
        self.last_folders = []
        self.scopes = ['Contacts.Read']
    def token(self, interactive=False):
        if self.account is None and self.expected_email:
            accounts = self.app.get_accounts(username=self.expected_email)
            if len(accounts) == 1:
                self.account = accounts[0]
        result = self.app.acquire_token_silent(self.scopes, account=self.account) if self.account else None
        if not (result and result.get('access_token')) and interactive:
            result = self.app.acquire_token_interactive(scopes=self.scopes, login_hint=self.expected_email, timeout=180)
            if result.get('access_token'):
                claims = result.get('id_token_claims', {})
                username = claims.get('preferred_username')
                accounts = self.app.get_accounts(username=username) if username else []
                if len(accounts) != 1:
                    raise RuntimeError('Unable to uniquely identify signed-in mailbox.')
                self.account = accounts[0]
        if not (result and result.get('access_token')):
            raise RuntimeError('Sign-in or consent required. Use Connect Microsoft 365. ' + str((result or {}).get('error','')))
        if not self.account or not self.account.get('home_account_id') or not self.account.get('username'):
            raise RuntimeError('Unable to identify signed-in mailbox.')
        if self.expected_email and self.account['username'].casefold() != self.expected_email:
            self.account = None
            raise RuntimeError('Signed-in account does not match expected_email in microsoft_sync.json.')
        return result['access_token']
    def fetch(self, interactive=False):
        import requests
        token = self.token(interactive)
        headers = {'Authorization':'Bearer '+token, 'Prefer':'IdType="ImmutableId"'}
        def pages(url):
            visited = set()
            while url:
                parsed = urlparse(url)
                if parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com' or not parsed.path.startswith('/v1.0/') or url in visited:
                    raise RuntimeError('Unexpected Graph pagination URL.')
                visited.add(url)
                r = requests.get(url, headers=headers, timeout=30, allow_redirects=False)
                if r.status_code != 200:
                    raise RuntimeError(f'Graph HTTP {r.status_code}. Refresh later or check permissions.')
                data = r.json()
                if not isinstance(data.get('value'), list):
                    raise RuntimeError('Unexpected Graph collection response.')
                yield from data['value']
                url = data.get('@odata.nextLink')
        # Keep the raw Graph contact objects (default returned fields), not just UI columns.
        query = '?$top=100'
        default = list(pages(BASE+'/me/contacts'+query))
        raw = {c['id']:c for c in default}
        folders = [{'name':'Default Contacts','id':None,'count':len(default)}]
        pending = list(pages(BASE+'/me/contactFolders?$top=100&$select=id,displayName'))
        visited = set()
        while pending:
            info = pending.pop()
            folder = info['id']
            if folder in visited: continue
            visited.add(folder)
            path = BASE+'/me/contactFolders/'+quote(folder,safe='')
            records = list(pages(path+'/contacts'+query))
            folders.append({'name':info.get('displayName','Contact folder'),'id':folder,'count':len(records)})
            for c in records: raw[c['id']] = c
            pending.extend(pages(path+'/childFolders?$top=100&$select=id,displayName'))
        contacts = sorted((normalize(c) for c in raw.values()), key=lambda c:c['name'].casefold())
        profile, account = self.account['home_account_id'], self.account['username']
        # Only replace the last complete snapshot after every page has succeeded.
        from contact_storage import save_microsoft
        self.last_path = save_microsoft(self.tenant, profile, account, list(raw.values()), folders, getattr(self,'user_alias',''))
        self.last_folders = folders
        return contacts, profile, account
