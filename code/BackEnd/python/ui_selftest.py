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
        self.assertEqual(alias+' | Speed Dial',a.dock_label.cget('text'))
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

    def test_grouped_contacts_and_dock_anchor(self):
        a=self.app
        a.raw_contacts=[{'id':i,'name':name,'company':'','phones':[phone],'email':'','source':'demo'} for i,name,phone in [('a','Alex Smith','3105550100'),('b','Alex Smith (Business Line)','+13105550100'),('c','Alex Smith (Cell)','3105550101')]]
        a.prefs.add('Favorites','b'); a.apply_preferences(); self.pump()
        self.assertEqual(len(a.contacts),1); c=a.contacts[0]
        self.assertEqual(len(c['phones']),2); self.assertTrue(a.is_in_group('Favorites',c['id']))
        self.assertEqual(len(a.tree.get_children()),1)
        a.expanded_contacts.add(c['id']); a.render(); self.assertEqual(len(a.tree.get_children()),3)
        child=next(iter(a.number_rows)); a.tree.selection_set(child); self.assertEqual(len(a.selected()['phones']),1)
        a.query.set('5550101'); self.assertEqual(len(a.tree.get_children()),3); a.query.set('')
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
        self.assertLessEqual(abs(a.dock.winfo_rooty()+a.dock.winfo_height()-bottom),3)
        self.assertLessEqual(abs(a.dock.winfo_rootx()+a.dock.winfo_width()-right),3)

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
            a.sidebar_inner.winfo_children()[1].invoke()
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

    def test_full_width_search_bar(self):
        a=self.app; r=self.root
        a.raw_contacts=[{'id':str(i),'name':name,'company':'','phones':phones,'email':'','source':'demo'} for i,name,phones in [(1,'Zoe Smith',['3105550100']),(2,'Alice Jones',['3105550101','3105550102']),(3,'Ben Brown',['3105550103']),(4,'Daniel Example',['3105550104'])]]
        a.prefs.change(lambda:a.prefs.groups.__setitem__('Favorites',[]))
        a.apply_preferences()
        for c in a.contacts:
            if c['id']!='4' and not a.is_in_group('Favorites',c['id']): a.add_group('Favorites',c)
        a.collapse(); self.pump(.4)
        right,bottom=a.workarea()
        self.assertEqual(a.dock.winfo_rootx(),0)
        self.assertEqual(a.dock.winfo_width(),right)
        self.assertEqual(a.dock.winfo_rooty()+a.dock.winfo_height(),bottom)
        self.assertTrue(a.dock_entry.winfo_ismapped()); self.assertFalse(a.dock_panel.winfo_ismapped())
        self.assertTrue(a.open_button.winfo_ismapped()); self.assertTrue(a.toggle_button.winfo_ismapped()); self.assertTrue(a.hide_button.winfo_ismapped())
        # The entry takes all available horizontal space except the controls.
        self.assertGreater(a.dock_entry.winfo_width(),a.dock.winfo_width()*0.60)
        self.assertEqual(len(a.dock_header.winfo_children()),2)
        self.assertEqual([w.contact_id for w in a.inner.winfo_children()],['2','3','1'])
        a.dock_entry.event_generate('<Button-1>',x=5,y=5); self.pump(.05)
        for char in 'Daniel':
            a.dock_entry.event_generate('<KeyPress>',keysym=char,state=1 if char.isupper() else 0); self.pump(.03)
            self.assertTrue(a.expanded)
            self.assertTrue(a.dock_panel.winfo_ismapped())
        self.assertEqual(a.dock_query.get(),'Daniel')
        self.pump(.35)
        self.assertIs(a.root.focus_get(),a.dock_entry)
        self.assertEqual(a.dock.winfo_rooty()+a.dock.winfo_height(),bottom)
        self.assertEqual([w.contact_id for w in a.inner.winfo_children()],['4'])
        with patch.object(a,'call') as call:
            a.inner.winfo_children()[0].winfo_children()[0].winfo_children()[0].event_generate('<Button-1>'); self.pump(.05)
            self.assertEqual(call.call_args.args[0]['id'],'4'); self.assertIs(call.call_args.args[1],a.dock)
            a.toggle_button.invoke(); self.pump(.35)
            self.assertFalse(a.expanded)
            a.dock_query.set('3105550104'); a.dock_entry.event_generate('<Return>'); self.pump(.05)
            self.assertEqual(call.call_args.args[0]['phones'],['3105550104'])
        self.assertTrue(a.expanded)
        a.dock_clear_search.invoke(); self.pump(.1)
        self.assertFalse(a.dock_panel.winfo_ismapped())
        a.dock_entry.insert(0,'No matching person'); self.pump(.35)
        self.assertTrue(a.expanded)
        self.assertEqual(a.inner.winfo_children()[0].cget('text'),'No matching contacts')
        a.dock_entry.delete(0,'end'); self.pump(.35)
        self.assertFalse(a.expanded)
        a.toggle_button.invoke(); self.pump(.35)
        self.assertEqual([w.contact_id for w in a.inner.winfo_children()],['2','3','1'])
        with patch.object(r,'report_callback_exception') as errors:
            a.inner.winfo_children()[0].winfo_children()[0].winfo_children()[0].event_generate('<Button-1>'); self.pump(.35)
            errors.assert_not_called()
        self.assertTrue(a.expanded); self.assertTrue(a.dock_panel.winfo_ismapped()); self.assertTrue(a.dock_entry.winfo_ismapped())
        self.assertIn('2',a.expanded_dock_contacts); self.assertEqual(len(a.inner.winfo_children()),5)
        self.assertEqual(a.dock.winfo_rooty()+a.dock.winfo_height(),bottom)
        a.dock_query.set('Alice'); self.pump(.1)
        a.toggle_button.invoke(); self.pump(.35)
        self.assertFalse(a.expanded); self.assertEqual(a.dock_query.get(),'Alice')
        a.dock_entry.event_generate('<Escape>'); self.pump(.1)
        self.assertEqual(a.search_text(a.dock_query),''); self.assertFalse(a.dock_panel.winfo_ismapped())
        a.toggle_button.invoke(); self.pump(.35)
        self.assertEqual(a.inner.winfo_children()[0].contact_id,'2')
        a.open_button.invoke(); self.pump(.25); self.assertEqual(r.state(),'normal')
        a.close_main(); self.pump(.25); self.assertEqual(r.state(),'iconic')
        a.hide_button.invoke(); self.pump(.25); self.assertFalse(a.dock.winfo_ismapped())
        r.deiconify(); self.pump(.5); self.assertTrue(a.dock.winfo_ismapped())

    def test_hide_bar_until_manager_reopened(self):
        a=self.app; r=self.root
        a.dock_entry.focus_force(); self.pump(.05)
        a.hide_button.invoke(); r.focus_force(); self.pump(.55)
        self.assertTrue(a.dock_hidden); self.assertFalse(a.dock.winfo_ismapped())
        other=tk.Toplevel(r); other.geometry('200x150+20+20'); other.focus_force(); self.pump(.25)
        self.assertTrue(a.dock_hidden); self.assertTrue(a.dock_restore_armed)
        r.focus_force(); self.pump(.35)
        self.assertFalse(a.dock_hidden); self.assertTrue(a.dock.winfo_ismapped())
        other.destroy()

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
