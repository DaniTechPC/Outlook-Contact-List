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
    def test_display_grouping(self):
        from contact_grouping import merge_contacts, phone_key
        from graph_client import normalize
        import copy
        records=[dict(normalize({'id':'m','displayName':'Alex Smith','givenName':'Alex','surname':'Smith','homePhones':['+13105550100'],'businessPhones':['3105550101']}),source='microsoft'),
                 {'id':'p','name':'alex smith (Home)','company':'','phones':['(310) 555-0100'],'email':'','source':'phone'},
                 {'id':'g','name':'Alex Smith - Mobile','company':'','phones':['3105550102'],'email':'','source':'google'},
                 {'id':'other','name':'Alex Smyth','company':'','phones':['3105550100'],'email':'','source':'google'}]
        original=copy.deepcopy(records); merged=merge_contacts(records)
        self.assertEqual(len(merged),2); c=merged[0]
        self.assertEqual(set(c['member_ids']),{'m','p','g'}); self.assertEqual(len(c['phones']),3)
        self.assertEqual({label for line in c['lines'] for label in line['labels']},{'Home','Business','Mobile'})
        self.assertEqual(records,original)
        self.assertEqual(len(merge_contacts(records,{'m','p','g'})),4)
        self.assertEqual(phone_key('+1 (310) 555-0100'),phone_key('3105550100'))
        self.assertNotEqual(phone_key('3105550100 ext 4'),phone_key('3105550100 ext 5'))
        self.assertNotEqual(phone_key('5550100'),phone_key('3105550100'))
        self.assertNotEqual(phone_key('+44 3105550100'),phone_key('3105550100'))
        single=merge_contacts([records[0],records[1]])[0]
        self.assertEqual(len(single['phones']),2)
        self.assertEqual(len(merge_contacts([records[1],dict(records[1],id='duplicate')])[0]['phones']),1)

    def test_labeled_names_and_single_name_duplicates(self):
        from contact_grouping import merge_contacts
        def record(i,name,phone,quick=''):
            return {'id':i,'name':name,'quick_name':quick,'company':'','email':'','phones':[phone],'source':'phone'}
        records=[record('1','Ben Randall (Business Line)','+13105550100','Ben Randall (Business Line)'),
                 record('2','Ben Randall (Cell)','3105550101'),
                 record('3','BEN RANDALL - Work Phone','3105550100'),
                 record('4','Ben Randall [Home Number]','3105550102'),
                 record('5','Ben Randall (Computer Repair)','3105550103','Ben Randall'),
                 record('6','Daniel','3105550104'),record('7','Daniel','+13105550104'),
                 record('8','Daniel','3105550105'),record('9','Daniel (Selling Gaming Computer)','3105550106')]
        merged=merge_contacts(records)
        ben=next(c for c in merged if c['name'].casefold()=='ben randall')
        self.assertEqual(set(ben['member_ids']),{'1','2','3','4'})
        self.assertEqual(len(ben['phones']),3)
        self.assertEqual({label for line in ben['lines'] for label in line['labels']},{'Business','Mobile','Home'})
        self.assertEqual(len(merged),5)
        self.assertTrue(any(set(c['member_ids'])=={'6','7'} for c in merged))
        self.assertEqual(len(merge_contacts(records,{'1','2','3','4'})),8)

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

    def test_teams_desktop_handoff(self):
        import os, webbrowser
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'@CallForwarding'/'python'))
        from teams_call import launch_call, call_url
        with patch.object(os,'startfile',create=True) as native, patch.object(webbrowser,'open') as browser:
            self.assertEqual(launch_call('3105550101'),'desktop')
            native.assert_called_once_with('msteams://teams.microsoft.com/l/call/0/0?users=4%3A%2B13105550101')
            browser.assert_not_called()
            native.side_effect=OSError('Unavailable')
            browser.return_value=True
            self.assertEqual(launch_call('3105550101'),'browser')
            browser.assert_called_once_with(call_url('3105550101'))
            browser.return_value=False
            with self.assertRaises(RuntimeError): launch_call('3105550101')
            with self.assertRaises(ValueError): launch_call('123')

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

    def test_microsoft_csv_formats(self):
        import csv
        from microsoft_csv import parse_csv
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'outlook.CSV'
            rows=[['First Name','Last Name','Company','Business Phone','Business Phone 2','Home Phone','Mobile Phone','E-mail Address','E-mail 2 Address','Notes'],
                  ['José','Smith','Example, Inc.','+13105550100','3105550101','3105550102','3105550103','test@example.invalid','other@example.invalid','line 1\nline 2'],
                  ['Alex','Jones','','','','','3105550104','','','']]
            with path.open('w',encoding='utf-8-sig',newline='') as f: csv.writer(f).writerows(rows)
            before=path.read_bytes(); result=parse_csv(path)
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(result[0]['name'],'José Smith')
            self.assertEqual(result[0]['company'],'Example, Inc.')
            self.assertEqual(len(result[0]['phones']),4)
            self.assertEqual(result[0]['phone_labels']['3105550101'],['Business'])
            self.assertEqual(result[0]['phone_labels']['3105550103'],['Mobile'])
            self.assertEqual(result[0]['email'],'test@example.invalid, other@example.invalid')
            with path.open('w',encoding='utf-8-sig',newline='') as f: csv.writer(f).writerows([rows[0],rows[2],rows[1],rows[1]])
            self.assertEqual({c['id'] for c in parse_csv(path)},{c['id'] for c in result})
            with path.open('w',encoding='utf-8-sig',newline='') as f:
                csv.writer(f).writerows([['Name','Company','Phones','Email'],['Alex Jones','',"'+13105550104; +44 20 7946 0958; 3105550105;ext=3",'test@example.invalid']])
            self.assertEqual(parse_csv(path)[0]['phones'],['+13105550104','+44 20 7946 0958','3105550105;ext=3'])
            path.write_text('Name;Company;Phone;Email\nRenée;Example;00123456789;test@example.invalid\n',encoding='cp1252')
            self.assertEqual(parse_csv(path)[0]['name'],'Renée')
            self.assertEqual(parse_csv(path)[0]['phones'],['00123456789'])
            path.write_text('Name,Phone\nTest User,+13105550100\n',encoding='utf-16')
            self.assertEqual(parse_csv(path)[0]['name'],'Test User')
            for bad in ('unknown,columns\n1,2\n','Name,Phone\nTest,123,extra\n','Name,Phone\n"unterminated,123\n'):
                path.write_text(bad)
                with self.assertRaises(ValueError): parse_csv(path)

    def test_microsoft_csv_sources_and_grouping(self):
        from contact_grouping import merge_contacts
        from graph_client import normalize
        cfg={'tenant_id':'12345678-1234-1234-1234-123456789abc','client_id':'12345678-1234-1234-1234-123456789abc','expected_email':'test@example.invalid'}
        with tempfile.TemporaryDirectory() as directory, patch.object(contact_storage,'CONTACTS_DIR',Path(directory)), patch.object(contact_sources,'CONTACTS_DIR',Path(directory)):
            folder=Path(directory)/'Microsoft'; folder.mkdir()
            path=folder/'manual.csv'; path.write_text('Name,Company,Mobile Phone,Business Phone\nAlex Smith,Example,3105550100,3105550101\n')
            other=folder/'other-profile'; other.mkdir(); (other/'private.csv').write_text('Name,Phone\nPrivate Contact,3105550199\n')
            local,demo,_,_,counts,warnings=contact_sources.load_sources({})
            self.assertFalse(demo); self.assertFalse(warnings)
            self.assertEqual(len(local),1); self.assertEqual(counts['microsoft_csv'],1)
            self.assertEqual(counts['microsoft'],0)
            raw=[{'id':'graph1','displayName':'Alex Smith','mobilePhone':'+13105550100'}]
            snapshot=contact_storage.save_microsoft(cfg['tenant_id'],'profile',cfg['expected_email'],raw,[],'Current')
            snapshot_bytes=snapshot.read_bytes(); csv_bytes=path.read_bytes()
            for live in (None,([normalize(raw[0])],'profile',cfg['expected_email'])):
                contacts,demo,_,_,counts,warnings=contact_sources.load_sources(cfg,live)
                self.assertFalse(demo); self.assertFalse(warnings)
                self.assertEqual(counts['microsoft'],1); self.assertEqual(counts['microsoft_csv'],1)
                grouped=merge_contacts(contacts)
                self.assertEqual(len(grouped),1); self.assertEqual(len(grouped[0]['phones']),2)
                self.assertEqual(grouped[0]['id'],'graph1')
            self.assertEqual(snapshot.read_bytes(),snapshot_bytes); self.assertEqual(path.read_bytes(),csv_bytes)
            other_cfg=dict(cfg,expected_email='other@example.invalid')
            self.assertEqual([c['source'] for c in contact_sources.load_sources(other_cfg)[0]],['microsoft_csv'])
            bad=folder/'bad.csv'; bad.write_text('Bad,Header\n1,2\n')
            contacts,_,_,_,_,warnings=contact_sources.load_sources(cfg)
            self.assertEqual(len(contacts),2); self.assertIn('Microsoft/bad.csv',warnings[0])
            path.unlink(); bad.unlink()
            self.assertEqual(len(contact_sources.load_sources(cfg)[0]),1)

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
