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
        # Some window managers maximize newly mapped windows by policy.
        if sys.platform.startswith('linux'): self.root.attributes('-zoomed',False)
        else: self.root.state('normal')
        self.root.geometry('1180x780+20+20'); self.pump(.3)
    def pump(self,seconds=.22):
        end=time.monotonic()+seconds
        while time.monotonic()<end:self.root.update();time.sleep(.01)
    def tearDown(self):
        self.app.exit();self.temp.cleanup()
    def test_manual_microsoft_csv_refresh(self):
        import contact_sources
        a=self.app
        folder=Path(self.temp.name)/'Microsoft'; folder.mkdir()
        path=folder/'manual.csv'
        path.write_text('Name,Company,Mobile Phone,Business Phone\nAlex Smith,Example,3105550100,3105550101\n')
        with patch.object(cm,'load_sources',side_effect=contact_sources.load_sources), patch.object(contact_sources,'CONTACTS_DIR',Path(self.temp.name)), patch.object(cm,'last_sync',return_value=None):
            a.refresh(); self.pump()
            self.assertEqual(len(a.contacts),1)
            contact=a.contacts[0]; self.assertEqual(contact['name'],'Alex Smith')
            self.assertEqual(len(contact['phones']),2)
            self.assertIn('Microsoft CSV: 1',a.info.cget('text'))
            a.query.set('Example'); self.assertEqual(a.tree.get_children(),())
            a.query.set('Alex'); self.assertEqual(a.tree.get_children(),(contact['id'],))
            a.toggle_dock(); self.pump()
            a.dock_query.set('Alex'); self.pump()
            self.assertTrue(a.expanded)
            self.assertEqual(a.inner.winfo_children()[0].winfo_children()[0].winfo_children()[0].cget('text').strip(),contact['name'])
            a.add_group('Favorites',contact); self.assertIn(contact['id'],a.favorites())
            a.refresh(); self.pump(); self.assertIn(contact['id'],a.favorites())
            path.write_text('Name,Company,Phone\nTaylor Jones,Example,3105550102\n')
            a.refresh(); self.pump()
            self.assertEqual([c['name'] for c in a.contacts],['Taylor Jones'])

    def test_personal_name_only_search(self):
        from graph_client import normalize
        from phone_import import parse_vcf
        a=self.app
        records=[dict(normalize({'id':'connor','displayName':'Connor Smith','givenName':'Connor','surname':'Smith','mobilePhone':'3105550101'}),source='microsoft'),
                 dict(normalize({'id':'nancy','displayName':'Nancy Brown - contact Connor','givenName':'Nancy','surname':'Brown','companyName':'Connor Inc','emailAddresses':[{'address':'connor@example.invalid'}],'personalNotes':'Ask Connor','mobilePhone':'3105550102'}),source='microsoft'),
                 {'id':'susan','name':'Susan Jones (Connor referral)','company':'Connor','email':'connor@example.invalid','phones':['3105550103'],'source':'demo'},
                 {'id':'connor-home','name':'Connor Smith (Home)','company':'Other','email':'','phones':['3105550104'],'source':'demo'}]
        vcf=Path(self.temp.name)/'test.vcf'
        vcf.write_text('BEGIN:VCARD\nVERSION:3.0\nN:White;Alice;;;\nFN:Alice White - Connor referral\nORG:Connor\nTEL:3105550105\nEND:VCARD\n')
        records+=parse_vcf(vcf)
        a.raw_contacts=records; a.apply_preferences(); self.pump()
        a.toggle_dock(); self.pump()
        for query, expected in [('con',['Connor Smith']),('SMITH CON',['Connor Smith']),('brown',['Nancy Brown - contact Connor']),('white',['Alice White - Connor referral']),('susan',['Susan Jones (Connor referral)']),('3105550101',[]),('example.invalid',[]),('referral',[]),('Other',[])]:
            a.query.set(query); a.dock_query.set(query); self.pump(.05)
            self.assertEqual([c['name'] for c in a.visible_contacts()],expected,query)
            self.assertEqual(len(a.tree.get_children()),len(expected),query)
            if expected:
                self.assertEqual(len(a.inner.winfo_children()),1,query)
                self.assertEqual([c['name'] for c in a.contacts if cm.matches(c,query)],expected,query)
            else:
                self.assertFalse(any(cm.matches(c,query) for c in a.contacts),query)
                self.assertEqual(a.inner.winfo_children()[0].cget('text'),'No matching contacts',query)
        # Direct dialing remains separate from contact filtering.
        with patch.object(a,'call') as call:
            a.dock_query.set('3105550101'); a.dock_entry.focus_force(); self.pump(.05)
            a.dock_entry.event_generate('<Return>'); self.pump(.05)
            call.assert_called_once_with({'name':'3105550101','phones':['3105550101']},a.dock)

    def test_duplicate_launch_restores_existing_windows(self):
        from main import watch_activation
        from unittest.mock import Mock
        a=self.app; r=self.root
        a.query.set('Andrew'); self.pump()
        a.close_main(); self.pump(); a.hide_dock(); self.pump()
        self.assertEqual(r.state(),'iconic')
        self.assertEqual(a.dock.state(),'withdrawn')
        guard=Mock(); guard.activation_pending.side_effect=[True,False,False,False,False,False,False,False,False,False]
        root_id=r.winfo_id(); dock_id=a.dock.winfo_id()
        watch_activation(r,a,guard); self.pump(.5)
        self.assertEqual(r.state(),'normal')
        self.assertTrue(a.dock.winfo_ismapped())
        self.assertEqual(a.query.get(),'Andrew')
        self.assertEqual(r.winfo_id(),root_id)
        self.assertEqual(a.dock.winfo_id(),dock_id)
        self.assertEqual(len([w for w in r.winfo_children() if isinstance(w,tk.Toplevel)]),1)
        a.restore_existing_instance(); self.pump(.2)
        self.assertEqual(a.query.get(),'Andrew')
        self.assertEqual(len([w for w in r.winfo_children() if isinstance(w,tk.Toplevel)]),1)

    def test_windows(self):
        a=self.app;r=self.root
        self.assertEqual(r.title(),'Contacts Manager')
        self.assertEqual(a.title.cget('text'),'Test User - Long Name | Contacts')
        for _ in range(3):
            a.toggle_dock();self.pump();self.assertTrue(a.dock_panel.winfo_ismapped())
            a.collapse();self.pump();self.assertFalse(a.dock_panel.winfo_ismapped())
        a.close_main();self.pump();self.assertEqual(r.state(),'iconic');self.assertTrue(a.dock.winfo_ismapped())
        a.hide_dock();self.pump();self.assertEqual(a.dock.state(),'withdrawn')
        r.deiconify();self.pump(.65);self.assertEqual(r.state(),'normal');self.assertTrue(a.dock.winfo_ismapped())
        a.show();self.pump();self.assertEqual(r.state(),'normal')
        a.toggle_dock();self.pump();a.show();self.pump();self.assertFalse(a.expanded)
        self.assertEqual(len([w for w in r.winfo_children() if isinstance(w,tk.Toplevel)]),1)
    def test_search_groups(self):
        a=self.app;a.query.set('5550101');self.assertEqual(a.tree.get_children(),())
        a.query.set('Other');self.assertEqual(a.tree.get_children(),())
        a.query.set('Taylor');self.assertEqual(a.tree.get_children(),('5',));a.query.set('')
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
        a.query.set('Taylor'); self.pump()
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
        row=a.inner.winfo_children()[0]; info,button,*_=row.winfo_children()
        hover(info.winfo_children()[0]); self.assertEqual(row.cget('bg'),cm.ROW_HOVER)
        hover(button); self.assertEqual(button.cget('text'),a.STAR)
        button.invoke(); self.pump(); self.assertIn('5',a.favorites())
        row=a.inner.winfo_children()[0]; info,button,*_=row.winfo_children()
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
        self.assertEqual(a.status.get(),'Last Sync: Not yet synced')
        self.assertTrue(any('Simulated connection failure' in e[2] for e in a.error_log))
        with patch.object(cm,'load_sources',return_value=([],False,'mailbox:test',None,{},['Unreadable cache'])):
            a.reload_sources()
        self.assertIn('m1',a.tree.get_children())
        self.assertEqual(a.status.get(),'Last Sync: Not yet synced')
        self.assertTrue(any('Unreadable cache' in e[2] for e in a.error_log))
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
            self.assertEqual(tuple(image.get(12,12)),(112,65,196))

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

    def test_grouped_contacts_and_dock_anchor(self):
        a=self.app
        a.raw_contacts=[{'id':i,'name':name,'company':'','phones':[phone],'email':'','source':'demo'} for i,name,phone in [('a','Alex Smith','3105550100'),('b','Alex Smith (Business Line)','+13105550100'),('c','Alex Smith (Cell)','3105550101')]]
        a.prefs.add('Favorites','b'); a.apply_preferences(); self.pump()
        self.assertEqual(len(a.contacts),1); c=a.contacts[0]
        self.assertEqual(len(c['phones']),2); self.assertTrue(a.is_in_group('Favorites',c['id']))
        self.assertEqual(len(a.tree.get_children()),1)
        a.expanded_contacts.add(c['id']); a.render(); self.assertEqual(len(a.tree.get_children()),3)
        child=next(iter(a.number_rows)); a.tree.selection_set(child); self.assertEqual(len(a.selected()['phones']),1)
        a.query.set('5550101'); self.assertEqual(len(a.tree.get_children()),0)
        a.query.set('Alex Smith'); self.assertEqual(len(a.tree.get_children()),3); a.query.set('')
        a.toggle_dock(); self.pump(); self.assertEqual(len(a.inner.winfo_children()),1)
        a.toggle_dock_contact(c); self.pump(); self.assertEqual(len(a.inner.winfo_children()),3)
        with patch.object(a,'confirm',return_value=True): a.remove_group('Favorites',c)
        self.assertFalse(a.is_in_group('Favorites',c['id']))
        a.set_separate(c,True); self.assertEqual(len(a.contacts),3)
        for item in list(a.contacts): a.set_separate(item,False)
        self.assertEqual(len(a.contacts),1)
        a.collapse(); self.pump(.3)
        # Repeated transitions before layout callbacks have settled.
        for _ in range(8):
            a.toggle_dock(); a.collapse()
        self.pump(.4)
        self.assertFalse(a.dock_panel.winfo_ismapped())
        right,bottom=a.workarea()
        self.assertLessEqual(abs(a.dock.winfo_rooty()+a.dock.winfo_height()-(bottom-8)),3)
        self.assertLessEqual(abs(a.dock.winfo_rootx()+a.dock.winfo_width()-(right-8)),3)

    def test_keypad(self):
        a=self.app; r=self.root
        self.assertTrue(a.keypad_panel.winfo_ismapped())
        self.assertFalse(hasattr(a,'keypad_button'))
        self.assertLess(a.keypad_panel.winfo_rootx(),a.tree.winfo_rootx())
        self.assertLessEqual(a.keypad_call.winfo_rooty()+a.keypad_call.winfo_height(),a.keypad_panel.winfo_rooty()+a.keypad_panel.winfo_height())
        with patch.object(a,'call') as call:
            a.keypad_keys['1'].invoke(); a.keypad_keys['2'].invoke(); a.keypad_keys['⌫'].invoke()
            self.assertEqual(a.keypad_entry.get(),'1')
            a.keypad_call.invoke(); call.assert_not_called()
            a.keypad_clear.invoke(); self.assertEqual(a.keypad_entry.get(),'')
            a.keypad_entry.insert(0,'+1 (310) 555-0101'); a.keypad_call.invoke()
            call.assert_called_once_with({'name':'+1 (310) 555-0101','phones':['+1 (310) 555-0101']},r)
        self.assertEqual(len([w for w in r.winfo_children() if isinstance(w,tk.Toplevel)]),1)

    def test_speed_dial_enter_and_larger_icons(self):
        a=self.app; a.toggle_dock(); self.pump()
        with patch.object(a,'call') as call:
            for text in ('Andrew Smith','310555','+1310555','555-0101','+0 123456789','3105550101 ext 4'):
                a.dock_query.set(text); a.dock_entry.event_generate('<Return>'); self.pump(.03)
            call.assert_not_called()
            for text in ('3105550101','+1 (310) 555-0101','13105550101','+44 20 7946 0958'):
                a.dock_query.set(text); a.dock_entry.event_generate('<Return>'); self.pump(.03)
                call.assert_called_with({'name':text,'phones':[text]},a.dock)
            self.assertEqual(call.call_count,4)
        a.dock_query.set('Susan'); self.pump()
        button=a.inner.winfo_children()[0].winfo_children()[1]
        self.assertGreaterEqual(int(str(a.style.lookup(button.cget('style'),'font')).split()[-2]),20)
        self.assertGreaterEqual(a.dock_arrows[False].width(),18)
        self.assertGreaterEqual(int(a.hover_overlay.cget('font').split()[-2]),20)

    def test_sidebar_favorites_and_alignment(self):
        a=self.app
        a.raw_contacts=[{'id':i,'name':n,'company':'Example','phones':ps,'email':'','source':'demo'} for i,n,ps in [('1','Zoe Smith',['3105550100']),('5','Alice Jones',['3105550101','3105550102'])]]
        a.apply_preferences(); self.pump()
        self.assertEqual(str(a.tree.column('name','anchor')),'w')
        self.assertEqual(str(a.tree.heading('name','anchor')),'w')
        for column in ('company','phone'):
            self.assertEqual(str(a.tree.column(column,'anchor')),'center')
            self.assertEqual(str(a.tree.heading(column,'anchor')),'center')
        for c in a.contacts:
            if not a.is_in_group('Favorites',c['id']): a.add_group('Favorites',c)
        self.pump()
        self.assertEqual(a.keypad_panel.winfo_width(),370)
        self.assertGreaterEqual(a.sidebar_canvas.winfo_height(),a.dock_row_height)
        self.assertEqual(len(a.sidebar_inner.winfo_children()),2)
        first=a.sidebar_inner.winfo_children()[0]
        self.assertIn('Alice Jones',first.winfo_children()[0].winfo_children()[0].cget('text'))
        a.toggle_sidebar_contact(a.contacts[0]); self.pump()
        self.assertEqual(len(a.sidebar_inner.winfo_children()),4)
        with patch.object(a,'call') as call:
            a.sidebar_inner.winfo_children()[1].winfo_children()[0].invoke()
            self.assertEqual(call.call_args.args[0]['phones'],['3105550101'])
            self.assertIs(call.call_args.args[1],self.root)
        with patch.object(a,'confirm',return_value=True): a.remove_group('Favorites',a.contacts[0])
        self.pump(); self.assertEqual(len(a.sidebar_inner.winfo_children()),1)
        self.assertEqual(len(a.inner.winfo_children()),1)
        row=a.sidebar_inner.winfo_children()[0]; a.dock_query.set('Zoe'); self.pump()
        self.assertIs(row,a.sidebar_inner.winfo_children()[0])
        self.assertEqual(a.dock_name_font.cget('size'),12)
        self.assertEqual(a.dock_phone_font.cget('size'),10)

    def test_maximized_dock_visibility(self):
        a=self.app; r=self.root
        a.toggle_dock(); self.pump()
        if sys.platform.startswith('linux'): r.attributes('-zoomed',True)
        else: r.state('zoomed')
        r.focus_force(); self.pump(.5)
        self.assertTrue(a.manager_maximized())
        self.assertTrue(a.dock_suppressed); self.assertFalse(a.dock.winfo_ismapped()); self.assertFalse(a.expanded)
        # Focus another top-level, then return to the active manager.
        other=tk.Toplevel(r); other.geometry('200x150+20+20'); other.focus_force(); self.pump(.4)
        self.assertFalse(a.dock_suppressed); self.assertTrue(a.dock.winfo_ismapped())
        r.focus_force(); self.pump(.4); self.assertTrue(a.dock_suppressed)
        other.destroy()
        if sys.platform.startswith('linux'): r.attributes('-zoomed',False)
        else: r.state('normal')
        self.pump(.5); self.assertFalse(a.dock_suppressed); self.assertTrue(a.dock.winfo_ismapped())
        a.hide_dock(); self.pump()
        with patch.object(a,'manager_maximized',return_value=True), patch.object(a,'manager_foreground',return_value=True): a.update_dock_visibility()
        a.update_dock_visibility(); self.assertTrue(a.dock_hidden); self.assertFalse(a.dock.winfo_ismapped())

    def test_type_to_search(self):
        a=self.app; r=self.root
        a.tree.focus_force(); self.pump(.05)
        a.tree.event_generate('<KeyPress>',keysym='S'); self.pump(.08)
        self.assertIs(r.focus_get(),a.entry)
        self.assertEqual(a.query.get(),'S')
        a.entry.event_generate('<KeyPress>',keysym='u'); self.pump(.08)
        self.assertEqual(a.query.get(),'Su')
        self.assertEqual(a.tree.get_children(),('5',))
        a.call_button.focus_force(); self.pump(.05)
        a.call_button.event_generate('<KeyPress>',keysym='s'); self.pump(.08)
        self.assertEqual(a.query.get(),'Sus')
        self.assertIs(r.focus_get(),a.entry)
        # Typing in the keypad, dock, or a modal edit field must never redirect.
        a.keypad_entry.focus_force(); a.keypad_focus(); self.pump(.05)
        a.keypad_entry.event_generate('<KeyPress>',keysym='3'); self.pump(.05)
        self.assertEqual(a.keypad_entry.get(),'3'); self.assertEqual(a.query.get(),'Sus')
        a.tree.focus_force(); self.pump(.05)
        a.tree.event_generate('<KeyPress>',keysym='a',state=4); self.pump(.05)
        self.assertEqual(a.query.get(),'Sus')
        a.toggle_dock(); self.pump()
        a.dock_entry.event_generate('<KeyPress>',keysym='A'); self.pump(.05)
        self.assertEqual(a.dock_query.get(),'A'); self.assertEqual(a.query.get(),'Sus')
        a.collapse(); self.pump()
        dialog=tk.Toplevel(r); field=tk.Entry(dialog); field.pack(); self.pump(.05)
        field.focus_force(); self.pump(.05)
        field.event_generate('<KeyPress>',keysym='x'); self.pump(.05)
        self.assertEqual(field.get(),'x'); self.assertEqual(a.query.get(),'Sus'); dialog.destroy()

    def test_type_to_search_after_actual_clicks(self):
        a=self.app; r=self.root
        def key(keysym,state=0):
            target=r.focus_get()
            self.assertIsNotNone(target)
            target.event_generate('<KeyPress>',keysym=keysym,state=state | (1 if len(keysym)==1 and keysym.isupper() else 0))
            self.pump(.06)
        def click(widget,x=5,y=5):
            widget.event_generate('<ButtonPress-1>',x=x,y=y)
            self.pump(.03)
            widget.event_generate('<ButtonRelease-1>',x=x,y=y)
            self.pump(.08)
        def start_in_keypad():
            a.query.set(''); a.keypad_value.set('')
            a.keypad_entry.focus_force(); a.keypad_focus(); self.pump(.06)
            key('3'); self.assertEqual(a.keypad_value.get(),'3')
        # Click a contact while the manual dial field was previously focused.
        start_in_keypad()
        x,y,w,h=a.tree.bbox('5','name'); click(a.tree,x+10,y+h//2)
        self.assertEqual(a.tree.selection(),('5',))
        self.assertIs(r.focus_get(),a.entry)  # before the first key, not after redirection
        key('S'); key('u'); key('s'); key('space'); key('T')
        self.assertIs(r.focus_get(),a.entry)
        self.assertEqual(a.query.get(),'Sus T'); self.assertEqual(a.keypad_value.get(),'3')
        self.assertEqual(a.tree.get_children(),('5',))
        # A label and a blank part of the manager used to leave focus in keypad.
        for surface in (a.info,a.status_label,a.tree,a.sidebar_canvas):
            start_in_keypad()
            click(surface,5, max(5,surface.winfo_height()-5))
            self.assertIs(r.focus_get(),a.entry)
            key('A'); key('n')
            self.assertEqual(a.query.get(),'An'); self.assertEqual(a.keypad_value.get(),'3')
            self.assertIs(r.focus_get(),a.entry)
        # Recreated group tabs and sidebar rows must also get the early bindtag.
        self.assertTrue(a.prefs.add_group('Work')); a.render_tabs(); self.pump()
        tab=next(w for w in a.tabs_inner.winfo_children() if w.cget('text')=='Work')
        self.assertEqual(tab.bindtags()[0],a.search_input_tag)
        start_in_keypad(); click(tab); self.assertIs(r.focus_get(),a.entry); key('S')
        self.assertEqual(a.query.get(),'S'); self.assertEqual(a.keypad_value.get(),'3')
        a.select_group('All Contacts'); a.query.set(''); self.pump()
        row=a.sidebar_inner.winfo_children()[0]
        self.assertEqual(row.bindtags()[0],a.search_input_tag)
        start_in_keypad(); click(row,2,2); self.assertIs(r.focus_get(),a.entry); key('A')
        self.assertEqual(a.query.get(),'A'); self.assertEqual(a.keypad_value.get(),'3')
        # The manual input remains an input when clicked; digit buttons also
        # intentionally give focus back to the manual input.
        a.keypad_value.set(''); click(a.keypad_entry); key('4')
        self.assertEqual(a.keypad_value.get(),'4'); self.assertEqual(a.query.get(),'A')
        a.keypad_keys['2'].invoke(); key('6')
        self.assertEqual(a.keypad_value.get(),'426'); self.assertEqual(a.query.get(),'A')

    def test_stale_focus_and_default_keyboard_route(self):
        a=self.app; r=self.root
        a.keypad_value.set('3105550101'); a.query.set('')
        a.keypad_focus(); self.pump(.08)
        # A non-input click ends the manual dialing session. Even if Windows
        # later returns focus to the old entry, typing goes to contact search.
        a.info.event_generate('<ButtonPress-1>',x=5,y=5); self.pump(.08)
        self.assertIsNone(a.manager_text_target)
        a.keypad_entry.focus_force(); self.pump(.08)
        a.keypad_entry.event_generate('<KeyPress>',keysym='S',state=1); self.pump(.08)
        self.assertEqual(a.query.get(),'S'); self.assertEqual(a.keypad_value.get(),'3105550101')
        self.assertIs(r.focus_get(),a.entry)
        # A stale dialog/menu counter cannot block a key in the main window.
        a.query.set(''); a.tree.focus_force(); self.pump(.06)
        a.modal=1
        try:
            a.tree.event_generate('<KeyPress>',keysym='a',state=0x40); self.pump(.06)
            self.assertEqual(a.query.get(),'a')
        finally: a.modal=0
        # Explicitly selecting the dial field still allows normal input.
        a.keypad_value.set(''); a.keypad_entry.event_generate('<ButtonPress-1>',x=10,y=8)
        a.keypad_entry.focus_force(); self.pump(.06)
        a.keypad_entry.event_generate('<KeyPress>',keysym='3'); self.pump(.06)
        self.assertEqual(a.keypad_value.get(),'3'); self.assertEqual(a.query.get(),'a')
        a.keypad_entry.event_generate('<Escape>'); self.pump(.06)
        self.assertIsNone(a.manager_text_target)
        self.assertIs(r.focus_get(),a.entry)
        self.assertEqual(a.query.get(),''); self.assertEqual(a.keypad_value.get(),'')

    def test_escape_returns_to_main_search(self):
        a=self.app; r=self.root
        self.assertTrue(a.prefs.add_group('Work'))
        a.prefs.add('Work','5')
        for target in (a.keypad_entry,a.tree,a.entry,a.call_button,a.info,a.sidebar_canvas):
            a.keypad_value.set('3105550101')
            a.select_group('Work'); a.query.set('Susan'); self.pump(.05)
            target.focus_force(); self.pump(.05)
            target.event_generate('<KeyPress-Escape>'); self.pump(.07)
            self.assertIs(r.focus_get(),a.entry)
            self.assertEqual(a.group,'All Contacts')
            self.assertEqual(a.query.get(),'')
            self.assertEqual(a.tree.get_children(),('1','5'))
            self.assertEqual(a.keypad_value.get(),'' if target is a.keypad_entry else '3105550101')
            a.entry.event_generate('<KeyPress>',keysym='A'); self.pump(.05)
            self.assertEqual(a.query.get(),'A')
        # Dial-pad button input is also a manual dialing session.
        a.keypad_value.set(''); a.keypad_keys['2'].invoke(); self.pump(.05)
        self.assertEqual(a.keypad_value.get(),'2')
        self.assertIs(r.focus_get(),a.keypad_entry)
        a.keypad_entry.event_generate('<KeyPress-Escape>'); self.pump(.07)
        self.assertEqual(a.keypad_value.get(),'')
        self.assertIs(r.focus_get(),a.entry)
        a.entry.event_generate('<KeyPress>',keysym='S'); self.pump(.05)
        self.assertEqual(a.query.get(),'S')
        # An Escape in a manager-owned naming dialog cancels rather than saves.
        a.select_group('Work'); a.query.set('Susan')
        def escape_dialog():
            field=r.focus_get()
            if field is None or field.winfo_toplevel() is r:
                r.after(30,escape_dialog); return
            field.event_generate('<KeyPress-Escape>')
        r.after(100,escape_dialog)
        self.assertIsNone(a.prompt('New group','Name:'))
        self.pump(.06)
        self.assertIs(r.focus_get(),a.entry); self.assertEqual(a.group,'All Contacts')
        self.assertEqual(a.query.get(),'')
        # The floating dock keeps its independent Escape-to-collapse shortcut.
        a.toggle_dock(); self.pump()
        a.dock_entry.event_generate('<KeyPress-Escape>'); self.pump()
        self.assertFalse(a.expanded)

    def test_context_menu_calls(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':i,'name':n,'company':'','phones':ps,'email':'','source':'demo'} for i,n,ps in [('1','Andrew Smith',['3105550100','3105550101']),('5','Susan Taylor',['3105550102']),('7','No Number',[])]]
        a.apply_preferences(); self.pump()
        def check_menu(widget,x,y,parent,phones):
            captured=[]
            def popup(menu,*args): captured.append(menu)
            with patch.object(tk.Menu,'tk_popup',popup), patch.object(a,'call') as call:
                widget.event_generate('<Button-3>',x=x,y=y); self.root.update_idletasks()
                self.assertEqual(len(captured),1)
                m=captured[0]; self.assertIn('Call',m.entrycget(0,'label'))
                if phones:
                    m.invoke(0); self.assertEqual(call.call_args.args[0]['phones'],phones); self.assertIs(call.call_args.args[1],parent)
                else:
                    self.assertEqual(m.entrycget(0,'state'),'disabled'); m.invoke(0); call.assert_not_called()
            self.pump(.15)
        for cid,phones in [('1',['3105550100','3105550101']),('5',['3105550102']),('7',[])]:
            x,y,w,h=a.tree.bbox(cid,'name'); check_menu(a.tree,x+5,y+h//2,r,phones)
        a.expanded_contacts.add('1'); a.render(); self.pump()
        child=next(i for i,c in a.number_rows.items() if c['phones']==['3105550101'])
        x,y,w,h=a.tree.bbox(child,'name'); check_menu(a.tree,x+5,y+h//2,r,['3105550101'])
        # The sidebar and floating Speed Dial both offer the same calling action.
        row=a.sidebar_inner.winfo_children()[0]; name=row.winfo_children()[0].winfo_children()[0]
        check_menu(name,5,5,r,['3105550100','3105550101'])
        a.toggle_dock(); self.pump(); row=a.inner.winfo_children()[0]; name=row.winfo_children()[0].winfo_children()[0]
        check_menu(name,5,5,a.dock,['3105550100','3105550101'])
        a.toggle_dock_contact(a.contacts[0]); self.pump()
        check_menu(a.inner.winfo_children()[2],5,5,a.dock,['3105550101'])
        self.assertEqual(a.modal,0)

    def test_name_buckets_and_dialpad_contact_selection(self):
        a=self.app; r=self.root
        names=[('- Special',['3105550100']),('Zoe Jones',['3105550101']),('(Unnamed contact)',['3105550102']),('Alice Brown',['3105550103','3105550104']),('Unknown Contact',['3105550105']),('123 Number',['3105550106']),('No Name',['3105550107']),('Bob NoPhone',[])]
        a.raw_contacts=[{'id':str(i+20),'name':name,'company':'Connor Inc','phones':phones,'email':'','source':'demo'} for i,(name,phones) in enumerate(names)]
        a.apply_preferences(); self.pump()
        order=lambda:[c['name'] for c in a.visible_contacts()]
        self.assertEqual(order()[:3],['Alice Brown','Bob NoPhone','Zoe Jones'])
        self.assertEqual(order()[3:5],['- Special','123 Number'])
        self.assertEqual(set(order()[-3:]),{'(Unnamed contact)','Unknown Contact','No Name'})
        a.sort_by('name'); self.assertEqual(order()[:3],['Zoe Jones','Bob NoPhone','Alice Brown'])
        self.assertEqual(set(order()[-3:]),{'(Unnamed contact)','Unknown Contact','No Name'})
        self.assertEqual([c['name'] for c in sorted(a.contacts,key=a.dock_sort_key)][:3],['Alice Brown','Bob NoPhone','Zoe Jones'])
        self.assertEqual(cm.name_sort_key('Unnamed Contact 2')[0],2)
        a.keypad_entry.focus_force(); a.keypad_focus(); self.pump(.06)
        with patch.object(a,'call') as call:
            a.keypad_value.set('Connor'); self.assertFalse(a.keypad_choices)
            a.keypad_value.set('Ali'); self.pump(.08)
            self.assertEqual([n for _,n in a.keypad_choices],[None])
            self.assertTrue(a.keypad_results.winfo_ismapped())
            a.keypad_entry.event_generate('<Return>'); self.pump(.05)
            self.assertEqual([n for _,n in a.keypad_choices],[None,'3105550103','3105550104'])
            a.keypad_entry.event_generate('<Down>'); a.keypad_entry.event_generate('<Down>'); self.pump(.05)
            a.keypad_entry.event_generate('<Return>'); self.pump(.05)
            self.assertEqual(a.keypad_value.get(),'Alice Brown'); call.assert_not_called()
            self.assertEqual(a.keypad_selected[:2],('Alice Brown','3105550104'))
            a.keypad_entry.event_generate('<Return>'); self.pump(.05); call.assert_not_called()
            a.keypad_call.invoke(); call.assert_called_once_with({'name':'Alice Brown','phones':['3105550104']},r)
            call.reset_mock()
            a.keypad_value.set('Ali'); self.pump(.05)
            card=a.keypad_cards[0][0][3]
            card.event_generate('<ButtonPress-1>',x=2,y=2)
            card.event_generate('<ButtonRelease-1>',x=2,y=2); self.pump(.08)
            self.assertIsNone(a.keypad_selected); self.assertEqual(a.keypad_value.get(),'Ali')
            card=a.keypad_cards[a.keypad_card_indices.index(1)][0][3]
            card.event_generate('<ButtonPress-1>',x=2,y=2)
            card.event_generate('<ButtonRelease-1>',x=2,y=2); self.pump(.08)
            self.assertEqual(a.keypad_value.get(),'Alice Brown'); self.assertEqual(a.keypad_selected[1],'3105550103'); call.assert_not_called()
            a.keypad_entry.event_generate('<Escape>'); self.pump(.08)
            self.assertEqual(a.keypad_value.get(),''); self.assertIs(r.focus_get(),a.entry)
        a.keypad_value.set('Ali'); a.keypad_entry.focus_force(); a.keypad_focus(); self.pump(.06)
        a.info.event_generate('<ButtonPress-1>',x=2,y=2); self.pump(.06)
        self.assertFalse(a.keypad_results.winfo_ismapped()); self.assertIs(r.focus_get(),a.entry)

    def test_first_name_then_last_name_everywhere(self):
        from graph_client import normalize
        from microsoft_csv import parse_csv
        from phone_import import parse_vcf
        a=self.app
        records=[dict(normalize({'id':i,'displayName':d,'givenName':f,'surname':l,'mobilePhone':n}),source='microsoft')
                 for i,d,f,l,n in [('a','Zebra, Ann','Ann','Zebra','3105550101'),
                                    ('b','Aardvark, Anna','Anna','Aardvark','3105550102'),
                                    ('c','Brown, Ann','Ann','Brown','3105550103'),
                                    ('d','Smith, Bob','Bob','Smith','3105550104')]]
        csv_path=Path(self.temp.name)/'names.csv'
        csv_path.write_text('First Name,Middle Name,Last Name,Phone\nAnn,Zoe,Adams,3105550105\n')
        csv_record=parse_csv(csv_path)[0]; records.append(csv_record)
        vcf=Path(self.temp.name)/'names.vcf'
        vcf.write_text('BEGIN:VCARD\nVERSION:3.0\nN:Clark;Ann;Zoe;;\nFN:Clark, Ann\nTEL:3105550106\nEND:VCARD\n')
        vcf_record=dict(parse_vcf(vcf)[0],source='phone'); records.append(vcf_record)
        for i,name,n in [('e','Davis, Ann','3105550107'),('f','- Ann','3105550108'),('g','(Unnamed contact)','3105550109')]:
            records.append(dict(id=i,name=name,phones=[n],company='',email='',source='demo'))
        a.raw_contacts=records; a.apply_preferences(); self.pump()
        expected=[csv_record['id'],'c',vcf_record['id'],'e','a','b','d','f','g']
        self.assertEqual(list(a.tree.get_children()),expected)
        for c in records: a.prefs.add('Favorites',c['id'])
        a.render_dock(); a.toggle_dock(); self.pump()
        self.assertEqual([c['id'] for c in a.favorite_contacts()],expected)
        a.dock_query.set('Ann'); self.pump()
        self.assertEqual([c['id'] for c in sorted((c for c in a.contacts if cm.matches(c,'Ann')),key=a.dock_sort_key)],expected[:6]+['f'])
        a.keypad_focus(); a.keypad_entry.focus_force(); a.keypad_value.set('Ann'); self.pump()
        self.assertEqual([n for _,n in a.keypad_choices],['3105550105','3105550103','3105550106','3105550107','3105550101','3105550102','3105550108'])
        a.sort_by('name'); self.assertEqual(list(a.tree.get_children()),list(reversed(expected[:7]))+expected[7:])
        a.prefs.edit('a',{'name':'Aaron Zebra','quick_name':'Aaron Zebra'}); a.apply_preferences()
        a.sort_by('name'); self.assertEqual(a.visible_contacts()[0]['id'],'a')

    def test_keypad_card_overlay_geometry(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':str(i+50),'name':f'Connor Person {i:02d}','company':'','phones':[f'31055501{i:02d}'],'email':'','source':'demo'} for i in range(12)]
        a.apply_preferences(); self.pump()
        before=(a.keypad_keys_frame.winfo_y(),a.keypad_keys_frame.winfo_height(),a.sidebar_canvas.winfo_rooty())
        a.keypad_focus(); a.keypad_entry.focus_force(); a.keypad_value.set('Con'); self.pump(.12)
        self.assertTrue(a.keypad_results.winfo_ismapped()); self.assertEqual(a.keypad_results.winfo_manager(),'place')
        self.assertEqual(len(a.keypad_cards),6); self.assertEqual(a.keypad_canvas.winfo_height(),4*(a.keypad_result_height+2))
        self.assertEqual(before,(a.keypad_keys_frame.winfo_y(),a.keypad_keys_frame.winfo_height(),a.sidebar_canvas.winfo_rooty()))
        self.assertEqual(a.keypad_results.winfo_rooty(),a.keypad_keys_frame.winfo_rooty())
        self.assertEqual(a.keypad_results.winfo_width(),a.keypad_keys_frame.winfo_width())
        self.assertIs(r.focus_get(),a.keypad_entry)
        card=a.keypad_cards[0][0][0]; a.update_keypad_results(); self.assertIs(card,a.keypad_cards[0][0][0])
        for _ in range(8): a.keypad_entry.event_generate('<Down>')
        self.pump(.08); self.assertEqual(a.keypad_choice_index,8); self.assertGreater(a.keypad_canvas.yview()[0],0)
        with patch.object(a,'call') as call:
            a.keypad_entry.event_generate('<Return>'); self.pump(.08)
            self.assertEqual(a.keypad_value.get(),'Connor Person 08'); self.assertEqual(a.keypad_selected[1],'3105550108'); call.assert_not_called()
            self.assertFalse(a.keypad_results.winfo_ismapped())
        a.keypad_value.set('Con'); self.pump(.08)
        a.keypad_entry.event_generate('<Escape>'); self.pump(.08)
        self.assertEqual(a.keypad_value.get(),''); self.assertIs(r.focus_get(),a.entry)
        self.assertFalse(a.keypad_results.winfo_ismapped())

    def test_keypad_search_reuses_cards_and_scrolls(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':str(i+500),'name':f'Connor Person {i:04d}' if i%2==0 else f'Nancy Person {i:04d}','company':'Connor','phones':[f'31055{i:05d}'],'email':'','source':'demo'} for i in range(1313)]
        a.apply_preferences(); self.pump(.06)
        a.keypad_focus(); a.keypad_entry.focus_force(); a.keypad_value.set('o'); self.pump(.06)
        self.assertEqual(len(a.keypad_choices),150)
        self.assertEqual(len(a.keypad_cards),6)
        cards=tuple(row[0][0] for row in a.keypad_cards)
        index=a.keypad_index
        for q in ('con','connor person 00','nancy','xxyy','con','connor person 013','n','con'):
            a.keypad_value.set(q); self.pump(.03)
            self.assertEqual(tuple(row[0][0] for row in a.keypad_cards),cards)
            self.assertIs(a.keypad_index,index)
            expected=[(c,line) for c in sorted(a.contacts,key=lambda c:cm.search_name_sort_key(c,cm.normalized_search_query(q))) if cm.matches(c,q) for line in c['lines'] if cm.dialable(line['number'])][:150]
            self.assertEqual([n for _,n in a.keypad_choices],[line['number'] for _,line in expected])
            if expected:
                self.assertEqual(a.keypad_card_indices[0],0)
                self.assertEqual(a.keypad_cards[0][0][3].cget('text'),expected[0][0].get('quick_name') or expected[0][0]['name'])
        a.keypad_canvas.yview_moveto(1); self.pump(.07)
        self.assertGreater(a.keypad_canvas.yview()[0],.9)
        index_to_click=149; slot=a.keypad_card_indices.index(index_to_click)
        expected=a.keypad_choices[index_to_click][1]
        with patch.object(a,'call') as call:
            card=a.keypad_cards[slot][0][3]
            card.event_generate('<ButtonPress-1>',x=2,y=2); card.event_generate('<ButtonRelease-1>',x=2,y=2); self.pump(.05)
            self.assertEqual(a.keypad_selected[1],expected); self.assertEqual(a.keypad_value.get(),a.keypad_selected[0]); call.assert_not_called()
        a.keypad_value.set('con'); self.pump(.05)
        a.keypad_select(149); self.pump(.05)
        self.assertGreater(a.keypad_canvas.yview()[0],.9)
        a.keypad_entry.event_generate('<Return>'); self.pump(.05)
        self.assertEqual(a.keypad_selected[1],expected); self.assertEqual(a.keypad_value.get(),a.keypad_selected[0])
        a.keypad_value.set('new person'); self.assertFalse(a.keypad_choices)
        a.raw_contacts=[{'id':'new','name':'New Person','company':'','phones':['3105551234'],'email':'','source':'demo'}]
        a.apply_preferences(); self.pump(.06)
        self.assertEqual([n for _,n in a.keypad_choices],['3105551234'])
        self.assertIsNot(a.keypad_index,index)

    def test_keypad_selected_name_and_safe_reset(self):
        a=self.app; r=self.root
        a.raw_contacts=[dict(id='work',name='Randall, Ben (Business Line)',first_name='Ben',last_name='Randall',phones=['3105550101'],company='',email='',source='demo'),
                        dict(id='cell',name='Randall, Ben (Cell)',first_name='Ben',last_name='Randall',phones=['3105550102'],company='',email='',source='demo')]
        a.apply_preferences(); self.pump(.05)
        a.keypad_focus(); a.keypad_entry.focus_force()
        with patch.object(a,'call') as call:
            for number in ('3105550101','3105550102'):
                a.keypad_value.set('Ben'); self.pump(.05)
                self.assertEqual([n for _,n in a.keypad_choices],[None])
                a.keypad_choose_index(0); self.pump(.05)
                index=next(i for i,(_,n) in enumerate(a.keypad_choices) if n==number)
                a.keypad_choose_index(index); self.pump(.05)
                self.assertEqual(a.keypad_value.get(),'Ben Randall')
                self.assertEqual(a.keypad_selected[:2],('Ben Randall',number))
                self.assertFalse(a.keypad_results.winfo_ismapped())
                a.update_keypad_results(); a.apply_preferences(); self.pump(.05)
                self.assertFalse(a.keypad_results.winfo_ismapped())
                call.assert_not_called()
                a.keypad_call.invoke(); call.assert_called_once_with({'name':'Ben Randall','phones':[number]},r)
                call.reset_mock()
            a.keypad_value.set('3105559999'); self.assertIsNone(a.keypad_selected)
            a.keypad_call.invoke(); call.assert_called_once_with({'name':'3105559999','phones':['3105559999']},r)
            call.reset_mock()
            a.keypad_value.set('Ben'); a.keypad_choose_index(0); a.keypad_choose_index(1); a.keypad_keys['4'].invoke()
            self.assertEqual(a.keypad_value.get(),'4'); self.assertIsNone(a.keypad_selected)
            a.keypad_value.set('Ben'); a.keypad_choose_index(0); a.keypad_choose_index(1); a.keypad_clear.invoke()
            self.assertEqual(a.keypad_value.get(),''); self.assertIsNone(a.keypad_selected)
            a.keypad_value.set('Ben'); a.keypad_choose_index(0); a.keypad_choose_index(1); a.keypad_entry.event_generate('<Escape>'); self.pump(.05)
            self.assertEqual(a.keypad_value.get(),''); self.assertIsNone(a.keypad_selected); self.assertIs(r.focus_get(),a.entry)
            call.assert_not_called()
        self.assertEqual(cm.keypad_person_name(dict(name='Smith, Alex (Home)')),'Alex Smith')

    def test_prefix_ranking_and_grouped_keypad(self):
        a=self.app; r=self.root
        records=[('abe','Abe Smith','3105550101'),('ben','Ben Randall (Business Line)','3105550102'),('ben2','Ben Randall (Cell)','3105550103'),('ben3','Ben Randall (Mobile Phone)','+1 3105550103'),('bea','Beatrice Adams','3105550104'),('al','Alice Benson','3105550105'),('bob','Bob Smith','3105550106')]
        a.raw_contacts=[dict(id=i,name=n,phones=[p],company='Ben' if i=='bob' else '',email='',source='demo') for i,n,p in records]
        a.apply_preferences(); self.pump(.05)
        a.query.set('be'); self.pump(.05)
        expected=['Beatrice Adams','Ben Randall','Alice Benson','Abe Smith']
        self.assertEqual([c['name'] for c in a.visible_contacts()],expected)
        a.sort_by('name'); self.assertEqual([c['name'] for c in a.visible_contacts()],['Ben Randall','Beatrice Adams','Alice Benson','Abe Smith'])
        a.sort_by('name'); a.query.set('')
        a.toggle_dock(); self.pump(.05); a.dock_query.set('be'); self.pump(.05)
        self.assertEqual([w.winfo_children()[0].winfo_children()[0].cget('text').strip() for w in a.inner.winfo_children()],expected)
        a.keypad_focus(); a.keypad_entry.focus_force(); a.keypad_value.set('be'); self.pump(.05)
        self.assertEqual([d[0] for d in a.keypad_details],expected)
        self.assertEqual(a.keypad_details[1][5],'group')
        self.assertEqual(a.keypad_details[1][7],2)
        cards=tuple(x[0][0] for x in a.keypad_cards)
        with patch.object(a,'call') as call:
            a.keypad_choose_index(1); self.pump(.05)
            self.assertEqual([d[5] for d in a.keypad_details],['line','group','child','child','line','line'])
            self.assertEqual(a.keypad_value.get(),'be'); self.assertIsNone(a.keypad_selected); call.assert_not_called()
            a.keypad_choose_index(1); self.pump(.05)
            self.assertEqual(len(a.keypad_details),4)
            a.keypad_choose_index(1); self.pump(.05)
            self.assertEqual(tuple(x[0][0] for x in a.keypad_cards)[:len(cards)],cards)
            n=a.keypad_details[3][2]
            a.keypad_choose_index(3); self.pump(.05)
            self.assertEqual(a.keypad_value.get(),'Ben Randall'); self.assertEqual(a.keypad_selected[1],n); call.assert_not_called()
            a.keypad_call.invoke(); call.assert_called_once_with({'name':'Ben Randall','phones':[n]},r)
        a.keypad_value.set('abe'); self.pump(.05)
        self.assertEqual([d[0] for d in a.keypad_details],['Abe Smith'])

    def test_favorite_search_priority(self):
        a=self.app
        records=[('abe','Abe Smith','3105550101'),('ben','Ben Randall (Business Line)','3105550102'),('ben2','Ben Randall (Cell)','3105550103'),('bea','Beatrice Adams','3105550104'),('al','Alice Benson','3105550105'),('zel','Zelda Benson','3105550106')]
        a.raw_contacts=[dict(id=i,name=n,phones=[p],company='',email='',source='demo') for i,n,p in records]
        a.apply_preferences()
        # Mark only a secondary grouped record as favorite to test membership.
        a.prefs.groups['Favorites'][:]=['ben2','abe','zel']
        a.render(); a.render_dock()
        self.assertEqual([c['name'] for c in a.visible_contacts()],['Abe Smith','Alice Benson','Beatrice Adams','Ben Randall','Zelda Benson'])
        a.query.set('be'); a.toggle_dock(); a.dock_query.set('be')
        a.keypad_focus(); a.keypad_value.set('be'); self.pump(.1)
        expected=['Ben Randall','Beatrice Adams','Zelda Benson','Alice Benson','Abe Smith']
        self.assertEqual([c['name'] for c in a.visible_contacts()],expected)
        self.assertEqual([w.winfo_children()[0].winfo_children()[0].cget('text').strip() for w in a.inner.winfo_children()],expected)
        self.assertEqual([d[0] for d in a.keypad_details],expected)
        a.sort_by('name'); self.assertEqual([c['name'] for c in a.visible_contacts()],expected)
        a.keypad_choose_index(0); self.assertEqual([d[5] for d in a.keypad_details[:3]],['group','child','child'])
        # Changing favorites should refresh all active results without retyping.
        a.prefs.groups['Favorites'][:]=['abe','bea']
        a.render(); a.render_dock(); self.pump(.05)
        self.assertEqual([d[0] for d in a.keypad_details if d[5]!='child'],['Beatrice Adams','Ben Randall','Alice Benson','Zelda Benson','Abe Smith'])
        self.assertEqual([c['name'] for c in a.visible_contacts()],['Beatrice Adams','Ben Randall','Zelda Benson','Alice Benson','Abe Smith'])
        self.assertEqual([c['name'] for c in a.favorite_contacts()],['Abe Smith','Beatrice Adams'])

    def test_native_transition_configuration(self):
        # Mock Win32 at the API boundary; a real DWM compositor is not available
        # in Linux. Check pointer types, BOOL, attribute, and one call per HWND.
        import ctypes
        from unittest.mock import Mock
        a=self.app
        get=Mock(return_value=1234); setter=Mock(return_value=0)
        fake=Mock(); fake.user32.GetAncestor=get; fake.dwmapi.DwmSetWindowAttribute=setter
        with patch.object(cm.os,'name','nt'), patch.object(ctypes,'windll',fake,create=True):
            a.configure_native_transitions(); a.configure_native_transitions()
        setter.assert_called_once(); args=setter.call_args.args
        self.assertEqual(args[0:2],(1234,3)); self.assertEqual(args[2]._obj.value,1)
        self.assertEqual(args[3],ctypes.sizeof(args[2]._obj)); self.assertTrue(a.native_transition_disabled)

    def test_phone_icons_and_light_theme(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':i,'name':name,'company':'','phones':phones,'email':'','source':'demo'} for i,name,phones in [('1','Alice Smith',['3105550101']),('5','Ben Smith',['3105550102','3105550103']),('7','No Phone',[]),('8','Invalid Phone',['123'])]]
        a.apply_preferences(); self.pump()
        self.assertEqual(a.tree.set('1','call'),cm.PHONE_ICON)
        for cid in ('5','7','8'): self.assertEqual(a.tree.set(cid,'call'),'')
        self.assertEqual(a.tree['displaycolumns'][0],'call')
        a.expanded_contacts.add('5'); a.render(); self.pump()
        child=next(i for i,c in a.number_rows.items() if c['phones']==['3105550103'])
        self.assertEqual(a.tree.set(child,'call'),cm.PHONE_ICON)
        with patch.object(a,'call') as call:
            for cid,number in [('1','3105550101'),(child,'3105550103')]:
                a.tree.see(cid); a.tree.xview_moveto(0); self.pump(.05)
                x,y,w,h=a.tree.bbox(cid,'call'); a.tree.event_generate('<ButtonRelease-1>',x=x+w//2,y=y+h//2); self.pump(.05)
                self.assertEqual(call.call_args.args[0]['phones'],[number])
            self.assertEqual(call.call_count,2)
        a.tree.xview_moveto(0); self.pump(.1)
        x,y,w,h=a.tree.bbox('1','call')
        a.tree.event_generate('<Motion>',x=x+w//2,y=y+h//2,warp=True); self.pump(.1)
        self.assertEqual(a.hover_cell,'call')
        self.assertEqual(a.hover_overlay.cget('bg'),cm.PURPLE)
        self.assertEqual(a.hover_overlay.winfo_width(),w)
        self.assertEqual(a.hover_overlay.winfo_height(),h)
        with patch.object(a,'call') as call:
            a.hover_overlay.event_generate('<ButtonRelease-1>'); self.pump(.05)
            call.assert_called_once(); self.assertEqual(call.call_args.args[0]['phones'],['3105550101'])
        a.clear_hover()
        a.toggle_dock(); self.pump()
        a.dock_query.set('Alice'); self.pump()
        row=a.inner.winfo_children()[0]; icon=next(w for w in row.winfo_children() if isinstance(w,cm.ttk.Button) and w.cget('text')==cm.PHONE_ICON)
        with patch.object(a,'call') as call:
            icon.invoke(); call.assert_called_once(); self.assertEqual(call.call_args.args[0]['phones'],['3105550101'])
        a.dock_query.set('Ben'); self.pump(); row=a.inner.winfo_children()[0]
        self.assertFalse(any(isinstance(w,cm.ttk.Button) and w.cget('text')==cm.PHONE_ICON for w in row.winfo_children()))
        a.toggle_dock_contact(a.contact_by_id['5']); self.pump()
        line=a.inner.winfo_children()[2]; icon=next(w for w in line.winfo_children() if w.cget('text')==cm.PHONE_ICON)
        with patch.object(a,'call') as call:
            icon.invoke(); self.assertEqual(call.call_args.args[0]['phones'],['3105550103'])
        self.assertEqual(r.cget('bg'),'#ffffff')
        self.assertEqual(a.style.lookup('Primary.TButton','foreground'),cm.ON_PURPLE)
        self.assertEqual(a.style.lookup(icon.cget('style'),'foreground'),cm.PURPLE)
        self.assertEqual(a.dock.winfo_width(),370)

    def test_native_resize_does_not_rebuild_contacts(self):
        a=self.app; r=self.root
        if sys.platform.startswith('linux'):
            r.attributes('-zoomed',False)
        else:
            r.state('normal')
        self.pump(.3)
        a.raw_contacts=[{'id':str(i),'name':f'Contact {i:04d}','company':'Example company','phones':['3105550101'],'email':'','source':'demo'} for i in range(1,1314)]
        a.apply_preferences(); self.pump()
        a.title.event_generate('<Motion>',x=2,y=2,warp=True); self.pump(.08); a.clear_hover()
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

    def test_errors_window_and_call_dispatch(self):
        a=self.app; r=self.root
        a.record_error('Configuration','Invalid test config'); a.record_error('Configuration','Invalid test config')
        a.show_errors(); self.pump(.08)
        self.assertIn('2 occurrences',a.error_text.get('1.0','end'))
        a.record_error('Import','Test CSV failure'); self.assertIn('Test CSV failure',a.error_text.get('1.0','end'))
        self.assertEqual(a.status.get(),'Last Sync: Not yet synced')
        a.report_callback_error(ValueError,ValueError('Test callback'),None)
        self.assertIn('Test callback',a.error_text.get('1.0','end'))
        a.error_window.event_generate('<Escape>'); self.pump(.08)
        a.demo=False
        with patch.object(cm,'launch_call',return_value='desktop') as launch:
            a.call({'name':'Test Person','phones':['3105550101']},r); self.pump(.2)
            launch.assert_called_once_with('3105550101')
        with patch.object(cm,'launch_call',side_effect=RuntimeError('Test call failed')):
            a.call({'name':'Test Person','phones':['3105550101']},r); self.pump(.35)
        self.assertTrue(any('Test call failed' in e[2] for e in a.error_log))
        self.assertEqual(a.status.get(),'Last Sync: Not yet synced')

    def test_incremental_render_and_restore(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':str(i),'name':f'Person {i:04d}','company':'Example','phones':['3105550101'],'email':'','source':'demo'} for i in range(1,1314)]
        a.apply_preferences(); self.pump(.1)
        a.title.event_generate('<Motion>',x=2,y=2,warp=True); self.pump(.08); a.clear_hover()
        with patch.object(a.tree,'insert',wraps=a.tree.insert) as insert, patch.object(a.tree,'delete',wraps=a.tree.delete) as delete, patch.object(a.tree,'item',wraps=a.tree.item) as item:
            a.render(); insert.assert_not_called(); delete.assert_not_called(); item.assert_not_called()
            a.sort_by('name'); insert.assert_not_called(); delete.assert_not_called()
            self.assertEqual(a.tree.get_children()[0],'1313')
        a.sort_by('name'); a.query.set('Person 0001'); self.pump(.1)
        self.assertEqual(a.tree.get_children(),('1',))
        a.query.set(''); self.pump(.1); self.assertEqual(len(a.tree.get_children()),1313)
        for i in range(2):
            r.iconify(); self.pump(.2); r.deiconify()
            if sys.platform.startswith('linux'): r.attributes('-zoomed',True)
            else: r.state('zoomed')
            r.focus_force(); self.pump(.3)
            self.assertTrue(a.manager_maximized()); self.assertTrue(a.dock_suppressed)
            self.assertEqual(r.cget('bg'),cm.BG)
            self.assertEqual(a.style.lookup('Contacts.Treeview','fieldbackground'),cm.BG)
            self.assertEqual(len(a.tree.get_children()),1313)
            if sys.platform.startswith('linux'): r.attributes('-zoomed',False)
            else: r.state('normal')
            self.pump(.25)
        self.assertTrue(a.dock.winfo_ismapped())

if __name__=='__main__':unittest.main(verbosity=2)
