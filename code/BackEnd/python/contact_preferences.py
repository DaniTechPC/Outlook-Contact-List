"""Account-scoped local organization; never changes raw upstream records."""
import json
from app_paths import FAVORITES_DIR
from contact_storage import atomic_json

class Preferences:
    def __init__(self, directory=None):
        self.directory = directory or FAVORITES_DIR
        self.path = self.directory / 'contact_preferences.json'
        self.data = self.read(self.path)
        self.legacy = self.read(self.directory / 'favorites.json')
        self.profile = 'demo'
    @staticmethod
    def read(path):
        try:
            data=json.loads(path.read_text(encoding='utf-8'))
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError): return {}
    def select(self, profile, old_profile=None):
        self.profile=profile
        if profile not in self.data:
            fav = self.legacy.get(profile, self.legacy.get(old_profile, ['1','2','3','4'] if profile=='demo' else []))
            self.data[profile]={'groups':{'Favorites':list(fav)},'edits':{},'excluded':[]}
        return self.current
    @property
    def current(self): return self.data[self.profile]
    @property
    def groups(self): return self.current['groups']
    def save(self): atomic_json(self.path,self.data)
    def change(self, action):
        import copy
        old=copy.deepcopy(self.data)
        try:
            result=action(); self.save(); return result
        except Exception:
            self.data=old; raise
    def add_group(self,name):
        name=name.strip()
        if not name or name.casefold() in ('all','all contacts') or any(n.casefold()==name.casefold() for n in self.groups): return False
        self.change(lambda:self.groups.update({name:[]}));return True
    def add(self,group,cid):
        if cid in self.groups[group]: return False
        self.change(lambda:self.groups[group].append(cid));return True
    def remove(self,group,cid):
        if cid in self.groups[group]: self.change(lambda:self.groups[group].remove(cid))
    def edit(self,cid,fields): self.change(lambda:self.current['edits'].update({cid:fields}))
    def exclude(self,cid):
        def action():
            if cid not in self.current['excluded']: self.current['excluded'].append(cid)
            self.current['edits'].pop(cid,None)
            for ids in self.groups.values():
                if cid in ids: ids.remove(cid)
        self.change(action)
    def apply(self,contacts):
        result=[]
        for c in contacts:
            if c['id'] in self.current['excluded']: continue
            edits=self.current['edits'].get(c['id'],{})
            record=dict(c,**edits)
            if 'name' in edits and edits['name'] != c['name']:
                # Local edits must not sort by obsolete upstream name fields.
                record.update(first_name='',last_name='',quick_name=edits['name'],search_name='')
            result.append(record)
        return result
    def restore(self): self.change(lambda:self.current.update({'excluded':[]}))
