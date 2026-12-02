"""Offline unit tests. All simulated contacts are fictional; no live services."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '@ContactSyncing' / 'python'))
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

if __name__ == '__main__': unittest.main(verbosity=2)
