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
        self.p2=patch.object(cm,'runtime_config',return_value=({'user_alias':'Test User - Long Name'},''))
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

    def test_clear_search_and_hover(self):
        a=self.app
        def hover(widget,x=None,y=None):
            widget.event_generate('<Motion>',x=x if x is not None else widget.winfo_width()//2,y=y if y is not None else widget.winfo_height()//2,warp=True)
            self.pump(.10)
        # Empty / placeholder queries have no clear button.
        self.assertFalse(a.clear_search.winfo_ismapped())
        a.query.set('Other'); self.pump()
        self.assertTrue(a.clear_search.winfo_ismapped())
        self.assertEqual(a.tree.get_children(),('5',))
        a.clear_search.invoke(); self.pump()
        self.assertFalse(a.clear_search.winfo_ismapped())
        self.assertEqual(a.tree.get_children(),('1','5'))
        # Full row highlight and separate action icon; moving away restores stripe.
        x,y,w,h=a.tree.bbox('5','name'); hover(a.tree,x+15,y+h//2)
        self.assertEqual(a.tree.item('5','tags'),('hover-odd',))
        x,y,w,h=a.tree.bbox('5','action'); hover(a.tree,x+w//2,y+h//2)
        self.assertEqual(a.hover_overlay.cget('text'),a.STAR)
        self.assertTrue(a.hover_overlay.winfo_ismapped())
        a.hover_overlay.event_generate('<ButtonRelease-1>'); self.pump()
        self.assertIn('5',a.favorites())
        x,y,w,h=a.tree.bbox('5','action'); hover(a.tree,x+w//2,y+h//2)
        self.assertEqual(a.hover_overlay.cget('text'),a.MINUS)
        self.assertEqual(a.hover_overlay.cget('fg'),cm.RED)
        with patch.object(a,'confirm',return_value=True):
            a.hover_overlay.event_generate('<ButtonRelease-1>'); self.pump()
        self.assertNotIn('5',a.favorites())
        hover(a.entry); self.assertEqual(a.tree.item('5','tags'),('odd',))
        # Clearing a search retains current group.
        a.select_group('Favorites'); a.query.set('Andrew'); self.pump(); a.clear_search.invoke(); self.pump()
        self.assertEqual(a.group,'Favorites'); self.assertEqual(a.tree.get_children(),('1',))
        a.toggle_dock(); self.pump()
        self.assertFalse(a.dock_clear_search.winfo_ismapped())
        a.dock_query.set('Susan'); self.pump()
        self.assertTrue(a.dock_clear_search.winfo_ismapped())
        row=a.inner.winfo_children()[0]; info,button=row.winfo_children()
        hover(info.winfo_children()[0]); self.assertEqual(row.cget('bg'),cm.ROW_HOVER)
        hover(button); self.assertEqual(button.cget('text'),a.STAR)
        button.invoke(); self.pump(); self.assertIn('5',a.favorites())
        row=a.inner.winfo_children()[0]; info,button=row.winfo_children()
        hover(button); self.assertEqual(button.cget('text'),a.MINUS)
        self.assertEqual(a.style.lookup(button.cget('style'),'foreground'),cm.RED)
        with patch.object(a,'confirm',return_value=True): button.invoke(); self.pump()
        self.assertNotIn('5',a.favorites())
        a.dock_clear_search.invoke(); self.pump()
        self.assertFalse(a.dock_clear_search.winfo_ismapped())
        self.assertEqual(len(a.inner.winfo_children()),1)
        self.assertTrue(a.expanded)

    def test_failed_sync_retains_contacts(self):
        a=self.app
        records=[{'id':'m1','name':'Cached Test','company':'','phones':['310-555-0101'],'email':'','source':'microsoft'}]
        with patch.object(cm,'load_sources',return_value=(records,False,'mailbox:test','profile',{},[])):
            a.reload_sources()
        a.busy=True; a.messages.put(('error','Simulated connection failure')); self.pump(.35)
        self.assertIn('m1',a.tree.get_children())
        self.assertIn('cached Outlook contacts',a.status.get())
        with patch.object(cm,'load_sources',return_value=([],False,'mailbox:test',None,{},['Unreadable cache'])):
            a.reload_sources()
        self.assertIn('m1',a.tree.get_children())
        self.assertIn('Sync failed',a.status.get())
        a.config_error='Invalid configuration'; a.graph=None
        with patch.object(cm,'Graph') as graph:
            a.start(False); self.pump(); graph.assert_not_called()
        # A complete and verified empty snapshot is a real update, not a failure.
        with patch.object(cm,'load_sources',return_value=([],False,'mailbox:test','profile',{},[])):
            a.reload_sources(([],'profile','test@example.invalid'))
        self.assertEqual(a.tree.get_children(),())

    def test_alias_refresh_and_clear_icons(self):
        a=self.app
        alias='Test User - José Office'
        with patch.object(cm,'runtime_config',return_value=({'user_alias':alias},'')):
            a.refresh(); self.pump()
        self.assertEqual(a.title.cget('text'),alias+' | Contacts')
        self.assertIn(alias+' | Speed Dial',a.toggle_button.cget('text'))
        for button in (a.clear_search,a.dock_clear_search):
            self.assertEqual(int(button.cget('bd')),0)
            self.assertEqual(int(button.cget('highlightthickness')),0)
            self.assertEqual(button.cget('bg'),cm.PANEL)
            self.assertEqual(button.cget('activebackground'),cm.PANEL)
            self.assertTrue(button.cget('image'))
        for image in a.clear_icons:
            self.assertTrue(image.transparency_get(0,0))
            self.assertGreater(min(image.get(12,12)),235)

    def test_five_speed_dial_rows_and_alphabetical_order(self):
        a=self.app
        names=['Zoe Jones','Charlie Smith','alice Adams','Frank Mills','Bob Brown','Debra Lane']
        a.raw_contacts=[{'id':str(i+10),'name':name,'quick_name':name,'company':str(9-i),'phones':['3105550101'],'email':'','source':'demo'} for i,name in enumerate(names)]
        a.apply_preferences()
        self.assertEqual(a.sort_key,'name'); self.assertFalse(a.sort_reverse)
        expected=sorted(a.raw_contacts,key=lambda c:c['name'].casefold())
        self.assertEqual(a.tree.get_children(),tuple(c['id'] for c in expected))
        for c in a.raw_contacts: a.add_group('Favorites',c)
        a.toggle_dock(); self.pump()
        rows=a.inner.winfo_children()
        shown=[row.winfo_children()[0].winfo_children()[0].cget('text') for row in rows]
        self.assertEqual(shown,[c['name'] for c in expected])
        self.assertEqual(len(rows),6)
        self.assertLessEqual(rows[4].winfo_y()+rows[4].winfo_height(),a.canvas.winfo_height())
        self.assertGreaterEqual(rows[5].winfo_y(),a.canvas.winfo_height())
        self.assertLess(a.dock_scroll.get()[1],1.0)
        a.sort_by('name'); self.assertEqual(a.tree.get_children(),tuple(c['id'] for c in reversed(expected)))
        a.sort_by('company'); a.render_dock(); self.pump()
        self.assertEqual([row.winfo_children()[0].winfo_children()[0].cget('text') for row in a.inner.winfo_children()],shown)
        a.dock_query.set('Smith'); self.pump()
        self.assertEqual(len(a.inner.winfo_children()),1)
        a.dock_clear_search.invoke(); self.pump()
        self.assertEqual(len(a.inner.winfo_children()),6)

    def test_native_resize_does_not_rebuild_contacts(self):
        a=self.app; r=self.root
        if sys.platform.startswith('linux'):
            r.attributes('-zoomed',False)
        else:
            r.state('normal')
        self.pump(.3)
        a.raw_contacts=[{'id':str(i),'name':f'Contact {i:04d}','company':'Example company','phones':['3105550101'],'email':'','source':'demo'} for i in range(1,1314)]
        a.apply_preferences(); self.pump()
        self.assertNotIn('resize_columns',r.bind('<Configure>'))
        self.assertEqual(a.tree.bind('<Configure>'),'')
        self.assertEqual(a.tabs_canvas.bind('<Configure>'),'')
        with patch.object(a,'render',wraps=a.render) as render, patch.object(a,'render_dock',wraps=a.render_dock) as dock, patch.object(a,'tab_scroll',wraps=a.tab_scroll) as tabs:
            observed=set()
            for width in (620,800,1150,650,1000)*4:
                r.geometry(f'{width}x600+30+30'); self.pump(.06); observed.add(r.winfo_width())
            self.assertGreaterEqual(len(observed),4)
            self.pump(.1)
            render.assert_not_called(); dock.assert_not_called(); tabs.assert_not_called()
        self.assertEqual(len(a.tree.get_children()),1313)
        self.assertTrue(a.tabs_scroll.winfo_ismapped())
        r.geometry('620x600+30+30'); self.pump(.15)
        a.tree.column("name",width=a.tree.winfo_width()+200,stretch=False); self.pump(.15)
        self.assertLess(a.hscroll.get()[1],1.0)
        a.vscroll.event_generate('<Enter>'); self.pump(.05)
        a.scroll_tree('y','moveto',0.4); self.pump(.05)
        self.assertGreater(a.vscroll.get()[0],0.0)
        a.scroll_tree('x','moveto',0.3); self.pump(.05)
        self.assertGreater(a.hscroll.get()[0],0.0)
        # No unnecessary list rebuild on a successful unchanged refresh.
        records=list(a.raw_contacts)
        with patch.object(cm,'load_sources',return_value=(records,a.demo,a.profile,None,{},[])), patch.object(a,'render',wraps=a.render) as render:
            a.reload_sources(); render.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
