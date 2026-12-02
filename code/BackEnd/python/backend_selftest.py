"""Offline unit tests. All simulated contacts are fictional; no live services."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '@ContactSyncing' / 'python'))
import contact_sources
import contact_storage
import phone_import
from graph_client import Graph, BASE


class Response:
    def __init__(self, data, status=200): self.data, self.status_code = data, status
    def json(self): return self.data


class BackendTests(unittest.TestCase):
    def test_graph_snapshot(self):
        graph = Graph.__new__(Graph)
        graph.tenant = 'test-tenant'
        graph.account = {'home_account_id':'test-profile','username':'test@example.invalid'}
        graph.token = lambda interactive: 'mock-token'
        records = [{'id':str(i), 'displayName':f'Test {i}', 'mobilePhone':'310-555-0100','personalNotes':'Synthetic note'} for i in range(1313)]
        pages = {}
        url = BASE+'/me/contacts?$top=100'
        for index in range(0,len(records),100):
            next_url = BASE+'/me/contacts?$skip='+str(index+100)
            pages[url] = Response({'value':records[index:index+100], **({'@odata.nextLink':next_url} if index+100<len(records) else {})})
            url = next_url
        folders_url = BASE+'/me/contactFolders?$top=100&$select=id,displayName'
        pages[folders_url] = Response({'value':[{'id':'folder','displayName':'Example'}]})
        folder_url = BASE+'/me/contactFolders/folder'
        pages[folder_url+'/contacts?$top=100'] = Response({'value':[records[0]]})
        pages[folder_url+'/childFolders?$top=100&$select=id,displayName'] = Response({'value':[]})
        with tempfile.TemporaryDirectory() as directory, patch.object(contact_storage,'CONTACTS_DIR',Path(directory)), patch('requests.get',side_effect=lambda url,**kw: pages[url]):
            contacts,_,_ = graph.fetch()
            self.assertEqual(len(contacts),1313)
            snapshot = graph.last_path.read_bytes()
            self.assertEqual(json.loads(snapshot)['contacts'][0]['personalNotes'],'Synthetic note')
            original = graph.last_path
            pages[folders_url] = Response({},503)
            with self.assertRaises(RuntimeError): graph.fetch()
            self.assertEqual(original.read_bytes(),snapshot)
            pages[folders_url] = Response({'value':[]})
            graph.account = {'home_account_id':'other-profile','username':'other@example.invalid'}
            graph.fetch()
            self.assertNotEqual(original,graph.last_path)
            self.assertEqual(original.read_bytes(),snapshot)

    def test_account_guard(self):
        graph = Graph.__new__(Graph)
        graph.account = {'username':'wrong@example.invalid','home_account_id':'wrong'}
        graph.expected_email = 'right@example.invalid'
        graph.scopes = ['Contacts.Read']
        class App:
            def acquire_token_silent(self,*args,**kwargs): return {'access_token':'mock'}
        graph.app = App()
        with self.assertRaises(RuntimeError): graph.token()
        self.assertIsNone(graph.account)

    def test_phone(self):
        raw = 'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Test\\, Person\r\nitem1.TEL;TYPE=CELL:+13105550100\r\nEMAIL:test@example.invalid\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:4.0\r\nFN:Second\r\n Person\r\nTEL;VALUE=uri:tel:+13105550101\r\nEND:VCARD\r\n'
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/'test.vcf';p.write_bytes(raw.encode())
            contacts=phone_import.parse_vcf(p)
            self.assertEqual([c['name'] for c in contacts],['Test, Person','SecondPerson'])
            self.assertEqual(contacts[1]['phones'],['+13105550101'])
            self.assertEqual(p.read_bytes(),raw.encode())
            p.write_text('BEGIN:VCARD\nVERSION:3.0\n')
            with self.assertRaises(ValueError): phone_import.parse_vcf(p)

    def test_cached_token(self):
        from unittest.mock import Mock
        graph = Graph.__new__(Graph)
        graph.account = None
        graph.expected_email = 'test@example.invalid'
        graph.scopes = ['Contacts.Read']
        graph.app = Mock()
        graph.app.get_accounts.return_value = [{'username':graph.expected_email,'home_account_id':'cached'}]
        graph.app.acquire_token_silent.return_value = {'access_token':'mock'}
        self.assertEqual(graph.token(True),'mock')
        graph.app.acquire_token_interactive.assert_not_called()
        graph.app.acquire_token_silent.return_value = None
        with self.assertRaises(RuntimeError): graph.token(False)
        graph.app.acquire_token_interactive.assert_not_called()

    def test_combined_sources(self):
        cfg={'tenant_id':'12345678-1234-1234-1234-123456789abc','client_id':'12345678-1234-1234-1234-123456789abc','expected_email':'test@example.invalid'}
        raw='BEGIN:VCARD\nVERSION:3.0\nFN:Local Test\nTEL:+13105550100\nEND:VCARD\n'
        with tempfile.TemporaryDirectory() as directory, patch.object(contact_storage,'CONTACTS_DIR',Path(directory)), patch.object(contact_sources,'CONTACTS_DIR',Path(directory)):
            for folder in ('Phone','GoogleContacts'):
                d=Path(directory)/folder; d.mkdir(); (d/'same.vcf').write_text(raw)
            contact_storage.save_microsoft(cfg['tenant_id'],'profile',cfg['expected_email'],[{'id':'m1','displayName':'Mailbox Test'}],[])
            contact_storage.save_microsoft('other-tenant','other-profile',cfg['expected_email'],[{'id':'m2','displayName':'Other Test'}],[])
            contacts,demo,profile,_,counts,warnings=contact_sources.load_sources(cfg)
            self.assertEqual(len(contacts),3)
            self.assertFalse(demo)
            self.assertEqual(counts,{'microsoft':1,'phone':1,'google':1})
            self.assertEqual(len({c['id'] for c in contacts}),3)
            self.assertFalse(warnings)
            self.assertEqual(contact_sources.load_sources(cfg)[2],profile)
            cfg['expected_email']='other@example.invalid'
            self.assertEqual(contact_sources.load_sources(cfg)[4]['microsoft'],0)

    def test_alias_migration_and_collision(self):
        from contact_storage import alias_folder
        tenant='test-tenant'; profile='test-profile'; email='test@example.invalid'
        with tempfile.TemporaryDirectory() as directory, patch.object(contact_storage,'CONTACTS_DIR',Path(directory)):
            old=contact_storage.save_microsoft(tenant,profile,email,[{'id':'one'}],[])
            new=contact_storage.save_microsoft(tenant,profile,email,[{'id':'one'}],[],'Jim Randall - Office')
            self.assertEqual(new.parent.name,'Jim Randall - Office');self.assertFalse(old.exists())
            copy=new.parent.parent/'Manual backup'/'contacts.json';copy.parent.mkdir();copy.write_bytes(new.read_bytes())
            renamed=contact_storage.save_microsoft(tenant,profile,email,[{'id':'one'}],[],'Other Alias')
            self.assertFalse(new.exists());self.assertTrue(copy.exists())
            collision=contact_storage.save_microsoft(tenant,'different','other@example.invalid',[{'id':'two'}],[],'Other Alias')
            self.assertNotEqual(collision,renamed);self.assertEqual(json.loads(renamed.read_text())['profile_id'],profile)
            self.assertEqual(alias_folder('CON','abc'),'_CON');self.assertEqual(alias_folder('../a:b','abc'),'.._a_b')
            self.assertLessEqual(len(alias_folder('😀'*120,'abcdef123').encode('utf-16-le')),160)

    def test_offline_config_recovery(self):
        import app_paths
        cfg={'tenant_id':'12345678-1234-1234-1234-123456789abc','client_id':'12345678-1234-1234-1234-123456789abc','expected_email':'test@example.invalid','user_alias':'Test User','refresh_seconds':120}
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory); config=base/'microsoft_sync.json'; contacts=base/'@Contacts'
            with patch.multiple(app_paths,PROJECT_ROOT=base,CONFIG_FILE=config,FAVORITES_DIR=base/'local'), patch.object(contact_storage,'CONTACTS_DIR',contacts), patch.object(contact_sources,'CONTACTS_DIR',contacts):
                config.write_text('{invalid')
                self.assertEqual(app_paths.runtime_config()[0],{})
                config.write_text(json.dumps(cfg),encoding='utf-8-sig')
                self.assertEqual(app_paths.runtime_config(),(cfg,''))
                path=contact_storage.save_microsoft(cfg['tenant_id'],'profile',cfg['expected_email'],[{'id':'m1','displayName':'Cached Test'}],[],cfg['user_alias'])
                snapshot=path.read_bytes()
                config.write_text('{invalid')
                recovered,error=app_paths.runtime_config()
                self.assertIn('offline contacts only',error)
                self.assertEqual(contact_sources.load_sources(recovered)[0][0]['name'],'Cached Test')
                self.assertEqual(path.read_bytes(),snapshot)
                bad_client=dict(cfg,client_id='invalid')
                config.write_text(json.dumps(bad_client))
                offline,error=app_paths.runtime_config()
                self.assertIn('Invalid client_id',error)
                self.assertEqual(contact_sources.load_sources(offline)[4]['microsoft'],1)
                cfg['expected_email']='different@example.invalid'
                config.write_text(json.dumps(cfg))
                self.assertEqual(app_paths.runtime_config(),(cfg,''))
                self.assertEqual(contact_sources.load_sources(cfg)[4]['microsoft'],0)
                config.write_text('{invalid')
                self.assertEqual(app_paths.runtime_config()[0]['expected_email'],cfg['expected_email'])

    def test_alias_separator_repair(self):
        import app_paths
        cfg={'tenant_id':'12345678-1234-1234-1234-123456789abc','client_id':'12345678-1234-1234-1234-123456789abc','expected_email':'test@example.invalid','user_alias':'Test - José \"Office\"','refresh_seconds':120}
        valid=json.dumps(cfg,ensure_ascii=False,indent=2)
        broken=valid.replace(',\n  "refresh_seconds"','\n  "refresh_seconds"')
        self.assertEqual(app_paths.parse_config(valid),(cfg,''))
        decoded,notice=app_paths.parse_config(broken)
        self.assertEqual(decoded,cfg)
        self.assertIn('Missing comma',notice)
        for malformed in (broken.replace(',\n  "client_id"','\n  "client_id"'),
                          valid.replace('120','"wrong"'),
                          valid.replace('"refresh_seconds": 120','"user_alias": "Other", "refresh_seconds": 120')):
            with self.assertRaises(ValueError): app_paths.parse_config(malformed)
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory); config=base/'microsoft_sync.json'; contacts=base/'@Contacts'
            with patch.multiple(app_paths,PROJECT_ROOT=base,CONFIG_FILE=config,FAVORITES_DIR=base/'local'), patch.object(contact_storage,'CONTACTS_DIR',contacts), patch.object(contact_sources,'CONTACTS_DIR',contacts):
                config.write_text(broken,encoding='utf-8')
                contact_storage.save_microsoft(cfg['tenant_id'],'profile',cfg['expected_email'],[{'id':'m1','displayName':'Cached Test'}],[],cfg['user_alias'])
                recovered,error=app_paths.runtime_config()
                self.assertEqual(error,'')
                self.assertEqual(recovered['user_alias'],cfg['user_alias'])
                self.assertTrue(contact_sources.configured(recovered))
                self.assertEqual(contact_sources.load_sources(recovered)[4]['microsoft'],1)
                self.assertEqual(config.read_text(),broken)
                config.write_text('{invalid')
                recovered,error=app_paths.runtime_config()
                self.assertIn('offline contacts only',error)
                self.assertEqual(contact_sources.load_sources(recovered)[4]['microsoft'],1)

if __name__ == '__main__': unittest.main(verbosity=2)
