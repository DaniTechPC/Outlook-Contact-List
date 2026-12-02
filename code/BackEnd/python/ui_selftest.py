"""Local-only GUI and preferences smoke tests. Run on an interactive desktop."""
import sys, tempfile, time, unittest, tkinter as tk
from pathlib import Path
from unittest.mock import patch
for folder in ('FrontEnd','@ContactSyncing','@CallForwarding'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/folder/'python'))
import contact_manager as cm
from contact_preferences import Preferences

class WindowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=tk.Tk()
        self.p1=patch.object(cm,'Preferences',lambda:Preferences(Path(self.temp.name)))
        self.p2=patch.object(cm,'load_config',return_value={'user_alias':'Test User - Long Name'})
        self.p3=patch.object(cm,'load_sources',return_value=([
            {'id':'1','name':'Andrew Smith','company':'Example','phones':['310-555-0101'],'email':'','source':'demo'},
            {'id':'5','name':'Susan Taylor','company':'Other','phones':['310-555-0105'],'email':'','source':'demo'}],True,'demo',None,{},[]))
        for p in (self.p1,self.p2,self.p3): p.start();self.addCleanup(p.stop)
        self.app=cm.App(self.root);self.pump()
    def pump(self,seconds=.22):
        end=time.monotonic()+seconds
        while time.monotonic()<end:self.root.update();time.sleep(.01)
    def tearDown(self):
        self.app.exit();self.temp.cleanup()
    def test_windows(self):
        a=self.app;r=self.root
        self.assertEqual(r.title(),'Contacts Manager')
        self.assertEqual(a.title.cget('text'),'Test User - Long Name | Contacts')
        for _ in range(3):
            a.toggle_dock();self.pump();self.assertTrue(a.dock_panel.winfo_ismapped())
            a.collapse();self.pump();self.assertFalse(a.dock_panel.winfo_ismapped())
        a.close_main();self.pump();self.assertEqual(r.state(),'iconic');self.assertTrue(a.dock.winfo_ismapped())
        a.hide_dock();self.pump();self.assertEqual(a.dock.state(),'withdrawn')
        r.deiconify();self.pump(.65);self.assertEqual(r.state(),'iconic');self.assertTrue(a.dock.winfo_ismapped())
        a.show();self.pump();self.assertEqual(r.state(),'normal')
        a.toggle_dock();self.pump();a.show();self.pump();self.assertFalse(a.expanded)
        self.assertEqual(len([w for w in r.winfo_children() if isinstance(w,tk.Toplevel)]),1)
    def test_search_groups(self):
        a=self.app;a.query.set('5550101');self.assertEqual(a.tree.get_children(),('1',))
        a.query.set('Other');self.assertEqual(a.tree.get_children(),('5',));a.query.set('')
        a.toggle_dock();self.pump();a.dock_query.set('Susan Taylor');self.pump();self.assertEqual(len(a.inner.winfo_children()),1)
        c=a.contacts[-1];a.add_group('Favorites',c);a.add_group('Favorites',c);self.assertEqual(a.notice.cget('text'),'Duplicate Found')
        self.assertTrue(a.prefs.add_group('Family'));a.add_group('Family',c);a.select_group('Family');self.assertEqual(a.tree.get_children(),('5',))
        a.prefs.remove('Family','5');a.render();self.assertEqual(a.tree.get_children(),())
        a.prefs.edit('5',{'name':'New name'});a.apply_preferences();self.assertTrue(any(x['name']=='New name' for x in a.contacts))
        a.prefs.exclude('5');a.apply_preferences();self.assertFalse(any(x['id']=='5' for x in a.contacts))
        p=Preferences(Path(self.temp.name));p.select('demo');self.assertIn('5',p.current['excluded']);self.assertIn('Family',p.groups)
        p.restore();self.assertEqual(p.current['excluded'],[])

if __name__=='__main__':unittest.main(verbosity=2)
