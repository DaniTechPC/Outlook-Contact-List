"""Single-window Contacts Manager and persistent, collapsible Speed Dial."""
# v0.4.19: non-input clicks explicitly transfer focus to the main search entry.
import csv, ctypes, os, queue, re, threading, tkinter as tk, webbrowser
from tkinter import ttk, filedialog, font as tkfont
from graph_client import Graph
from teams_call import call_url
from app_paths import CONTACTS_DIR, runtime_config
from contact_sources import configured, load_sources, last_sync
from contact_preferences import Preferences
from contact_grouping import merge_contacts
from icon_data import ICON_PNG

ROW_HOVER='#293b31'; ALT_HOVER='#24352c'
BG='#0d100f'; PANEL='#171c19'; ROW='#1f2522'; ALT='#151917'; GREEN='#173d32'; ACCENT='#397759'; WHITE='#f5faf7'; MUTED='#c1d0c8'; RED='#ff817d'; FONT='Segoe UI'


def format_phone(value):
    """Format North American numbers for display, without changing raw data.

    Preserve other international numbers and unfamiliar dialing strings.
    Never infer a missing area code or country code.
    """
    original = str(value or '').strip()
    if not original:
        return ''
    # Preserve common extensions rather than treating them as phone digits.
    extension = re.search(r'(?:\s*(?:ext\.?|extension|x|#)\s*|;ext=)([0-9]+)\s*$', original, re.IGNORECASE)
    base = original[:extension.start()].strip() if extension else original
    if not re.fullmatch(r'\+?[0-9\s().-]+', base):
        return original
    digits = re.sub(r'[^0-9]', '', base)
    prefix = ''
    if base.startswith('+'):
        if len(digits) != 11 or not digits.startswith('1'):
            return original
        prefix, digits = '+1 ', digits[1:]
    elif len(digits) == 11 and digits.startswith('1'):
        prefix, digits = '+1 ', digits[1:]
    if len(digits) == 10:
        result = f'{prefix}({digits[:3]}) {digits[3:6]}-{digits[6:]}'
    elif len(digits) == 7 and not prefix:
        result = f'{digits[:3]}-{digits[3:]}'
    else:
        return original
    return result + (f' ext. {extension.group(1)}' if extension else '')


def manual_number(value):
    """Validate a manually entered full dialing string, never a search name."""
    number=value.strip()
    # Use the existing Teams validation, with an explicit completeness check
    # for NANP numbers. Other international plans have variable lengths.
    call_url(number)
    digits=re.sub(r'[^0-9]','',number)
    if number.startswith('+') and ((digits.startswith('1') and len(digits)!=11) or digits.startswith('0')):
        raise ValueError('Enter a full phone number including its area code.')
    return number


def aligned_phone(value):
    text=format_phone(value)
    # Figure spaces reserve the same digit-width positions as the country code.
    return "\u2007\u2007 "+text if text.startswith("(") else text

def matches(c, text):
    q=text.strip().casefold()
    if any(matches(member,text) for member in c.get('members', [])):
        return True
    if not q:
        return True
    if all(part in ' '.join([c['name'],c['company'],c['email'],*c['phones']]).casefold() for part in q.split()):
        return True
    digits=re.sub(r'\D','',q)
    return bool(digits and not re.search(r'[a-z]',q) and any(digits in re.sub(r'\D','',p) for p in c['phones']))


class App:
    HINT='Search name, phone or company'
    PERSON='👤'
    STAR='★'
    MINUS='−'
    PLUS='+'
    REFRESH='↻'

    def __init__(self, root):
        self.root=root; self.contacts=[]; self.raw_contacts=[]; self.demo=True; self.graph=None; self.busy=False; self.profile='demo'; self.messages=queue.Queue(); self.expanded=False; self.dock_hidden=False; self.main_hidden=False; self.modal=0; self.group='All Contacts'; self.sync_detail=''; self.toast_job=None; self.last_click=False; self.closing=False; self.hover_action_row=None
        self.expanded_contacts=set(); self.expanded_dock_contacts=set(); self.expanded_sidebar_contacts=set(); self.sidebar_signature=None; self.dock_suppressed=False; self.number_rows={}; self.dock_layout_jobs=[]; self.dock_layout_generation=0; self.dock_hide_generation=0; self.dock_restore_armed=False; self.dock_hide_guard=False
        self.sort_key="name"; self.sort_reverse=False; self.hover_overlay=None; self.hover_row=None; self.hover_original_tags=(); self.hover_leave_job=None
        self.prefs=Preferences(); self.prefs.select('demo')
        self.cfg,self.config_error=runtime_config()
        self.source_detail=''; self.last_success=None
        self.alias=self.cfg.get('user_alias','').strip() or 'Randall'

        root.title('Contacts Manager'); root.geometry('1180x820'); root.minsize(620,700); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',self.close_main)
        self.icon=tk.PhotoImage(data=ICON_PNG); root.iconphoto(True,self.icon)
        self.style=ttk.Style(root); self.style.theme_use('clam'); self.images=[]; self.setup_style()

        header=tk.Frame(root,bg=GREEN,padx=22,pady=14); header.pack(fill='x')
        self.title=tk.Label(header,text=f'{self.alias} | Contacts',font=(FONT,20,'bold'),fg=WHITE,bg=GREEN,anchor='w',justify='left')
        self.title.pack(side='left',fill='x',expand=True)
        self.title.configure(cursor='hand2'); self.title.bind('<Button-1>',lambda e:self.go_all())
        # Fixed wrapping avoids changing geometry repeatedly during border drags.
        self.title.configure(wraplength=400)
        self.more=tk.Menubutton(header,text='More Options ▾',font=(FONT,10,'bold'),bg=GREEN,fg=WHITE,activebackground=ACCENT,activeforeground=WHITE,relief='flat',cursor='hand2',bd=0,highlightthickness=0)
        self.more.pack(side='right')
        m=self.menu(self.more); self.more.configure(menu=m)
        for label,cmd in [('Connect Microsoft 365',self.connect),('Export CSV',self.export),('Restore removed contacts',self.restore_removed)]:
            m.add_command(label=label,command=cmd)
        m.add_separator(); m.add_command(label='Exit Program',foreground=RED,command=self.exit)

        searchbar=tk.Frame(root,bg=BG,padx=22); searchbar.pack(fill='x',pady=(12,8))
        self.query=tk.StringVar(); self.query.trace_add('write',lambda *_:self.render())
        # A solid native entry avoids stretching a nine-slice image on every resize.
        search_field=tk.Frame(searchbar,bg=PANEL,bd=0,highlightthickness=0); search_field.pack(side='left',fill='x',expand=True,padx=(0,10))
        self.entry=tk.Entry(search_field,textvariable=self.query,font=(FONT,13,'bold'),bg=PANEL,fg=WHITE,insertbackground=WHITE,relief='flat',bd=0,highlightthickness=0,selectbackground=ACCENT,selectforeground=WHITE)
        self.entry.pack(fill='x',padx=(12,40),ipady=9)
        self.clear_search=self.search_clear_button(search_field,self.entry,self.query)
        self.placeholder(self.entry,self.query)
        # Transparent, antialiased refresh icon; no button tile or outline.
        self.refresh_image=tk.PhotoImage(data='iVBORw0KGgoAAAANSUhEUgAAABwAAAAcCAYAAAByDd+UAAADiElEQVR4nLVWz2skRRR+r6p7nEnMQRYCe/DoSSRhl4VEYZFFkAX36MmDgrcc1j9h/wnBo0dhc/VsRGHXXWQTnJXcc5mbMOnu6q569erzMN3OTGYmmQn4oGDe1HvfV6/6/SiiWwqAjIio9PW3AKBIKH31e7vHq/zMBgQMwADIWjIDIGO2w6AxxKRk2HxUoNhlZlxHeiPRCU6y62yKxp0lJEQk1CKftn52me21QAAMMyciigBMCGGfrN1PpJZocj1B6aXh9BeB9iwzeegeEf1KRJtF2J3wxcXFICAeNVGGjQZcFScNKu/+Kb2LAFAGd7xxhAAsM+u4Gh9s9bd/yMjuqwWJCpXeRebp4Zk5y/L8PRFJiUAA9tr/dRn2QtgdWSH1o77JfzbGDrx4spklESmssTsxaWSiLoLULmbDyDnTmOTzrd7Wbx3WjddYhepBiOJq8SEmRS3Nn4XUn10G94mPIQKAQBGR5q6300pff9PiLdxgNkPGRITRaLTNbH80xgwsZwTV7zSLxzv87oiIaBzcQ2vNB0H8OVFOlNL7eWbuSFI2hr9SpeF2r/8TgLyNfGV0GRHRZaiOAMCFOvoor4qi2G3389vU1kqftrDzKrhzUU0xKcZN+bgj6+yeA7YtfjuzsnYZAPYZnhkX/dfj4D5eSvq8/XYl/L1GQ1IkVMENW7BNutEEx7vvAcDHIC6EQwDccRgioi+7bA3p3jsmZzNRX7YZtjYhTb/Z/UQUezbPQHqfmdFxzIExz+nYgKiTrlROzSQhAVAza7DJ6dcW5v+I+UoQ8wowl8a36/ZXfK9gTgiPu+vrmTc+CdJEPWyTYHUtLUpqfQ4TgXwSUM+8meOYnmS9slglnc24KR/HpBDVVAV3vrJ+1yn8m8iKotj1UV65UEcAuAzV0Sz2sgjNaDTadtK8jUmhAGKMT0uUd1szninybvIzEVGJ8m6M8akCiEnhpHk7Go2222awstusat6vG2meLJtxAGwjzZNamtcTWx9CFFeF6sEsZidrjadGGurnfWqk/puI/qBpIhkiOujngw87m5S0bpJ8sZMPfrlxPF2NdFyND0TjaTeOdGHeA9ruAYBoPB1X44Nlka1N2j0xQpRhLX6BsBaPEGUYEI9eXFwMbiK7trgxfUQRlj6irJLqWa/XO5u1637fSrDGM5GI6AQn2Trzcu321YIxLfbfRERg5ts0+/9f/gWxhoE3GxIuZAAAAABJRU5ErkJggg==')
        self.refresh_button=ttk.Button(searchbar,image=self.refresh_image,command=self.refresh,style=self.flat_style(BG,BG,15,None,9,7),cursor='hand2')
        self.refresh_button.pack(side='right')

        self.info=tk.Label(root,bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w',padx=23); self.info.pack(fill='x',pady=(0,4))
        self.status=tk.StringVar(); self.status_label=tk.Label(root,textvariable=self.status,bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w',justify='left',padx=23); self.status_label.pack(fill='x',pady=(0,10)); self.status_label.configure(wraplength=560)

        tabs=tk.Frame(root,bg=BG,padx=22); tabs.pack(fill='x',pady=(0,8))
        self.call_button=self.btn(tabs,'☎  Call Selected',self.selected_call,True); self.call_button.pack(side='right',anchor='n',padx=(12,0))
        tabs_left=tk.Frame(tabs,bg=BG); tabs_left.pack(side='left',fill='both',expand=True)
        self.tabs_canvas=tk.Canvas(tabs_left,bg=BG,height=44,highlightthickness=0); self.tabs_canvas.pack(fill='x',expand=True)
        self.tabs_scroll=ttk.Scrollbar(tabs_left,orient='horizontal',style='Dark.Horizontal.TScrollbar',takefocus=False,command=self.tabs_canvas.xview)
        # Keep the strip height stable; no pack/unpack feedback during live resize.
        self.tabs_scroll.pack(fill='x')
        self.tabs_canvas.configure(xscrollcommand=self.tabs_scroll.set)
        self.tabs_inner=tk.Frame(self.tabs_canvas,bg=BG)
        self.tabs_id=self.tabs_canvas.create_window((0,0),window=self.tabs_inner,anchor='nw')
        self.tabs_inner.bind('<Configure>',lambda e:self.tab_scroll())

        self.notice=tk.Label(root,text='',bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w',padx=23); self.notice.pack(side='bottom',fill='x')
        content=tk.Frame(root,bg=BG,padx=22); content.pack(fill='both',expand=True,pady=(0,5))
        self.keypad_panel=tk.Frame(content,bg=PANEL,padx=10,pady=10,width=370); self.keypad_panel.pack(side='left',fill='y',padx=(0,12)); self.keypad_panel.pack_propagate(False)
        self.build_keypad(self.keypad_panel)
        contact_list=tk.Frame(content,bg=BG); contact_list.pack(side='left',fill='both',expand=True)
        self.tree=ttk.Treeview(contact_list,columns=('name','company','phone','action'),show='headings',selectmode='browse',style='Contacts.Treeview')
        for key,label,width,minimum in [('name','Name',265,190),('company','Company',180,120),('phone','Phone',220,195),('action','',64,64)]:
            self.tree.heading(key,text=label,anchor='w' if key=='name' else 'center',command=(lambda k=key:self.sort_by(k)) if key!='action' else '')
            self.tree.column(key,width=width,minwidth=minimum,stretch=key!='action',anchor='w' if key=='name' else 'center')
        self.tree.tag_configure('even',background=ROW,foreground=WHITE)
        self.tree.tag_configure('odd',background=ALT,foreground=WHITE)
        self.tree.tag_configure('hover-even',background=ROW_HOVER,foreground=WHITE)
        self.tree.tag_configure('hover-odd',background=ALT_HOVER,foreground=WHITE)
        self.vscroll=ttk.Scrollbar(contact_list,orient='vertical',style='Dark.Vertical.TScrollbar',takefocus=False,command=lambda *args:self.scroll_tree('y',*args)); self.vscroll.pack(side='right',fill='y')
        self.hscroll=ttk.Scrollbar(contact_list,orient='horizontal',style='Dark.Horizontal.TScrollbar',takefocus=False,command=lambda *args:self.scroll_tree('x',*args)); self.hscroll.pack(side='bottom',fill='x')
        self.tree.pack(side='left',fill='both',expand=True); self.tree.configure(yscrollcommand=self.vscroll.set,xscrollcommand=self.hscroll.set)
        self.tree.bind('<ButtonRelease-1>',self.tree_click); self.tree.bind('<Double-1>',self.tree_double); self.tree.bind('<Button-3>',self.context); self.tree.bind('<Return>',lambda e:self.selected_call())
        self.tree.bind('<Motion>',self.tree_motion,add='+'); self.tree.bind('<Leave>',self.tree_leave,add='+')
        # The only resize-time hook is armed on demand while a hover is visible.
        self.hover_resize_binding=None
        self.tree.bind('<MouseWheel>',lambda e:self.clear_hover(),add='+'); self.tree.bind('<Button-4>',lambda e:self.clear_hover(),add='+'); self.tree.bind('<Button-5>',lambda e:self.clear_hover(),add='+')
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.clear_hover(),add='+')
        self.hover_overlay=tk.Label(self.tree,text=self.MINUS,fg=RED,bg=ROW,font=(FONT,21,'bold'),cursor='hand2',bd=0,highlightthickness=0)
        self.hover_overlay.bind('<ButtonRelease-1>',self.hover_click); self.hover_overlay.bind('<Leave>',self.tree_leave); self.hover_overlay.bind('<MouseWheel>',self.overlay_wheel); self.hover_overlay.bind('<Button-4>',self.overlay_wheel); self.hover_overlay.bind('<Button-5>',self.overlay_wheel)
        self.update_headings()

        self.dock=tk.Toplevel(root); self.dock.withdraw(); self.dock.overrideredirect(True); self.dock.attributes('-topmost',True); self.dock.configure(bg=GREEN)
        self.dock_body=tk.Frame(self.dock,bg=GREEN,padx=0,pady=0); self.dock_body.pack(fill='both',expand=True)
        self.dock_header=tk.Frame(self.dock_body,bg=GREEN,padx=8,pady=6); self.dock_header.pack(side='bottom',fill='x')
        # The search field is always accessible. Only the optional results tray
        # expands; the horizontal bar never disappears on an ordinary collapse.
        controls=tk.Frame(self.dock_header,bg=GREEN); controls.pack(side='right',fill='y',padx=(6,0))
        self.hide_button=self.flat_button(controls,self.MINUS,self.hide_dock,bg=GREEN,hover=ACCENT,size=18,width=2,padx=4,pady=5)
        self.hide_button.pack(side='right',fill='y')
        self.open_button=self.flat_button(controls,'Contacts Manager',self.show,bg=GREEN,hover=ACCENT,size=11,padx=8,pady=5)
        self.open_button.pack(side='right',fill='y',padx=3)
        self.toggle_button=self.flat_button(controls,'▴',self.toggle_dock,bg=GREEN,hover=ACCENT,size=20,width=2,padx=4,pady=5)
        self.toggle_button.pack(side='right',fill='y')
        search_section=tk.Frame(self.dock_header,bg=GREEN); search_section.pack(side='left',fill='y',padx=(0,8))
        self.dock_label=tk.Label(search_section,text=self.alias+' | Speed Dial',bg=GREEN,fg=WHITE,font=(FONT,9,'bold'),anchor='w')
        self.dock_label.pack(fill='x',padx=3)
        self.dock_query=tk.StringVar(); self.dock_query.trace_add('write',lambda *_:self.render_dock())
        dock_search=tk.Frame(search_section,bg=PANEL,bd=0,highlightthickness=0); dock_search.pack(fill='both',expand=True)
        self.dock_entry=tk.Entry(dock_search,textvariable=self.dock_query,width=25,font=(FONT,12,'bold'),bg=PANEL,fg=WHITE,insertbackground=WHITE,relief='flat',bd=0,highlightthickness=0,selectbackground=ACCENT,selectforeground=WHITE)
        self.dock_entry.pack(fill='both',expand=True,padx=(8,34),ipady=6)
        self.dock_clear_search=self.search_clear_button(dock_search,self.dock_entry,self.dock_query)
        self.placeholder(self.dock_entry,self.dock_query)
        self.dock_entry.bind('<Button-1>',self.focus_dock_search,add='+')
        self.dock_entry.bind('<Return>',self.dock_submit)
        self.dock_entry.bind('<KP_Enter>',self.dock_submit)
        self.bar_items=[]; self.bar_query=''; self.bar_signature=None; self.bar_cards=[]
        self.bar_results=tk.Frame(self.dock_header,bg=GREEN,width=1,height=1)
        self.bar_results.pack(side='left',fill='both',expand=True)
        self.bar_results.pack_propagate(False)
        self.bar_results.bind('<Configure>',lambda e:self.render_bar(e.width))
        self.dock_panel=tk.Frame(self.dock_body,bg=GREEN,padx=9,pady=5)
        self.dock_title_button=tk.Label(self.dock_panel,text='Favorites',bg=GREEN,fg=WHITE,font=(FONT,11,'bold'),anchor='w')
        self.dock_title_button.pack(fill='x',pady=(0,4))
        panel=tk.Frame(self.dock_panel,bg=GREEN); panel.pack(fill='both',expand=True)
        # Size once from actual font metrics, so five complete rows fit at the
        # current DPI without introducing any window-resize callbacks.
        self.dock_name_font=tkfont.Font(root=self.root,font=(FONT,12,'bold'))
        self.dock_phone_font=tkfont.Font(root=self.root,font=(FONT,10,'bold'))
        self.dock_arrows={}
        for opened in (False,True):
            img=tk.PhotoImage(master=self.root,width=19,height=19)
            for i in range(9):
                if opened: img.put(WHITE,to=(2+i,5+i,17-i,6+i)) if 2+i<17-i else None
                else: img.put(WHITE,to=(5+i,2+i,6+i,17-i)) if 2+i<17-i else None
            self.dock_arrows[opened]=img
        probe=self.flat_button(panel,self.STAR,lambda:None,bg=ROW,hover=ROW,size=21,width=2,padx=2,pady=2)
        self.dock_row_height=max(self.dock_name_font.metrics('linespace')+self.dock_phone_font.metrics('linespace')+1,probe.winfo_reqheight())+8
        probe.destroy()
        self.dock_row_gap=2
        self.bar_results.configure(height=self.dock_row_height)
        self.canvas=tk.Canvas(panel,bg=GREEN,highlightthickness=0,height=5*(self.dock_row_height+self.dock_row_gap),width=330); self.canvas.pack(side='left',fill='both',expand=True)
        self.dock_scroll=ttk.Scrollbar(panel,orient='vertical',style='Dark.Vertical.TScrollbar',takefocus=False,command=self.canvas.yview); self.dock_scroll.pack(side='right',fill='y'); self.canvas.configure(yscrollcommand=self.dock_scroll.set)
        self.inner=tk.Frame(self.canvas,bg=GREEN)
        self.inner_id=self.canvas.create_window((0,0),window=self.inner,anchor='nw')
        self.inner.bind('<Configure>',lambda _:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(self.inner_id,width=e.width))
        self.dock_notice=tk.Label(self.dock_panel,bg=GREEN,fg=WHITE,font=(FONT,9,'bold'),anchor='w'); self.dock_notice.pack(fill='x',pady=0)

        self.dock.bind('<Escape>',self.dock_escape); self.dock.bind('<FocusOut>',self.focus_out,add='+'); self.dock.bind('<MouseWheel>',self.wheel,add='+'); self.dock.bind('<Button-4>',self.wheel,add='+'); self.dock.bind('<Button-5>',self.wheel,add='+')
        root.bind('<Map>',self.on_map,add='+'); root.bind('<Unmap>',self.on_unmap,add='+'); root.bind('<FocusIn>',self.on_focus,add='+'); root.bind_all('<Button-1>',self.inside_app_click,add='+')

        self.build_sidebar_favorites(self.keypad_panel)
        self.search_input_tag = 'ManagerSearchInput'
        self.manager_text_target = None
        self.manager_click_generation = 0
        root.bind_class(self.search_input_tag,'<KeyPress>',self.type_to_search)
        root.bind_class(self.search_input_tag,'<Escape>',self.manager_escape)
        root.bind_class(self.search_input_tag,'<Button-1>',self.manager_click_focus)
        root.bind_class(self.search_input_tag,'<Button-3>',self.manager_click_focus)
        root.bind_class(self.search_input_tag,'<ButtonRelease-1>',self.manager_click_release)
        self.register_search_input(root)
        # Toplevel fallback also catches widgets created after initialization.
        root.bind('<KeyPress>',self.manager_key_fallback,add='+')
        root.bind('<Escape>',self.manager_escape,add='+')
        root.bind('<Button-1>',self.manager_mouse_fallback,add='+')
        root.bind('<Button-3>',self.manager_mouse_fallback,add='+')
        root.bind('<ButtonRelease-1>',self.manager_release_fallback,add='+')
        self.reload_sources(); self.dock.deiconify(); self.layout_dock(); self.poll(); root.after(100,self.outside_poll); root.after(50,lambda:self.start(False)); root.after(self.refresh_ms(),self.auto)
        root.after_idle(self.initial_search_focus)

    TEXT_INPUT_CLASSES = frozenset(('Entry','TEntry','Text','Spinbox','TSpinbox','TCombobox'))

    def manager_event(self,widget):
        # A stale modal counter must not disable typing in the main window.
        # The actual Tk grab and toplevel identify real modal windows/menus.
        if self.closing or not isinstance(widget,tk.Misc): return False
        try:
            if widget.winfo_toplevel()!=self.root or isinstance(widget,tk.Menu): return False
            grab=self.root.grab_current()
            return grab is None or (grab.winfo_toplevel()==self.root and not isinstance(grab,tk.Menu))
        except (tk.TclError,KeyError): return False

    def register_search_input(self,widget):
        """Run before widget/class bindings; never tag other top-level windows."""
        if widget.winfo_toplevel()!=self.root or isinstance(widget,tk.Menu):
            return
        tags=widget.bindtags()
        if self.search_input_tag not in tags:
            widget.bindtags((self.search_input_tag,*tags))
        for child in widget.winfo_children():
            self.register_search_input(child)

    def initial_search_focus(self):
        if not self.closing and self.root.focus_get() in (None,self.root):
            self.entry.focus_set()

    def manager_mouse_fallback(self,event):
        if isinstance(event.widget,tk.Misc) and self.search_input_tag not in event.widget.bindtags():
            self.manager_click_focus(event)

    def manager_key_fallback(self,event):
        if isinstance(event.widget,tk.Misc) and self.search_input_tag not in event.widget.bindtags():
            return self.type_to_search(event)

    def manager_click_focus(self,event):
        """A click on anything but an editable field ends the typing session."""
        widget=event.widget
        if not self.manager_event(widget): return
        self.manager_click_generation+=1
        if widget.winfo_class() in self.TEXT_INPUT_CLASSES:
            self.manager_text_target=widget
            return
        self.manager_text_target=None
        # Native widget bindings can assign focus again during the same click.
        # Transfer focus now and again at idle, after those bindings finish.
        # The search entry, not a non-editable tree/label, owns keyboard focus.
        self.focus_main_search()
        generation=self.manager_click_generation
        self.root.after_idle(lambda:self.settle_manager_click(generation))

    def manager_release_fallback(self,event):
        if isinstance(event.widget,tk.Misc) and self.search_input_tag not in event.widget.bindtags():
            self.manager_click_release(event)

    def manager_click_release(self,event):
        if not self.manager_event(event.widget) or self.manager_text_target is not None:
            return
        generation=self.manager_click_generation
        self.root.after_idle(lambda:self.settle_manager_click(generation))

    def focus_main_search(self):
        if not self.manager_event(self.root): return
        # On Windows, focus_set can merely remember the desired child when
        # the native toplevel does not yet own focus. Force only inside the
        # already foreground manager; never steal focus from another app.
        if os.name=='nt' and self.manager_foreground():
            self.entry.focus_force()
        else:
            self.entry.focus_set()
        self.entry.icursor('end')

    def settle_manager_click(self,generation):
        if self.closing or generation!=self.manager_click_generation or self.manager_text_target is not None:
            return
        self.focus_main_search()

    def keypad_focus(self):
        # Keypad buttons explicitly opt into manual number entry.
        self.manager_click_generation+=1
        self.manager_text_target=self.keypad_entry
        self.keypad_entry.focus_set()

    def manager_tab_focus(self):
        if not self.manager_event(self.root): return
        focus=self.root.focus_get()
        if focus is not None and focus.winfo_toplevel()==self.root:
            self.manager_text_target=focus if focus.winfo_class() in self.TEXT_INPUT_CLASSES else None

    def manager_escape(self,event=None):
        if not self.manager_event(event.widget if event is not None else self.root): return
        # Escape exits manual dialing as well as returning to contact search.
        if event is not None and (event.widget is self.keypad_entry or self.manager_text_target is self.keypad_entry):
            self.keypad_value.set('')
        self.manager_text_target=None
        self.manager_click_generation+=1
        self.entry.focus_set()
        self.query.set('')
        if self.group!='All Contacts':
            self.select_group('All Contacts')
        self.entry.selection_clear()
        self.entry.icursor(0)
        selected=self.tree.selection()
        if selected: self.tree.selection_remove(*selected)
        self.tree.yview_moveto(0)
        return 'break'

    def type_to_search(self,event):
        """Default to contact search even if a previously selected entry kept focus."""
        widget=event.widget
        if not self.manager_event(widget): return
        if event.keysym in ('Tab','ISO_Left_Tab'):
            self.root.after_idle(self.manager_tab_focus)
            return
        # Main search is always a valid destination. Other entries require an
        # explicit click, Tab navigation or keypad command to keep keyboard input.
        if widget is self.entry or widget is self.manager_text_target:
            return
        # Do not swallow shortcuts or navigation.
        # Do not treat NumLock/other platform modifier bits as shortcuts.
        if event.state & (0x0004 | 0x0008 | 0x20000): return
        char=event.char
        if not char or not char.isprintable(): return
        query=self.search_text(self.query)
        self.manager_text_target=None
        self.manager_click_generation+=1
        self.focus_main_search()
        self.query.set(query+char)
        self.entry.selection_clear()
        self.entry.icursor('end')
        return 'break'

    def placeholder(self,entry,var):
        var.set(self.HINT)
        def enter(_):
            if var.get()==self.HINT: var.set('')
        def leave(_):
            if not var.get(): var.set(self.HINT)
        entry.bind('<FocusIn>',enter,add='+'); entry.bind('<FocusOut>',leave,add='+')

    def search_clear_button(self,parent,entry,var):
        # Reserve the trailing icon space even when empty; never cover typed text.
        def clear():
            entry.focus_set()
            var.set('')
            entry.icursor(0)
        # A genuine RGBA image, not a font glyph or themed button surface.
        # The search field and button share the same background in all states.
        if not hasattr(self, 'clear_icons'):
            self.clear_icons = [tk.PhotoImage(data=i) for i in ['iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAAB2ElEQVR4nO2Uv27UQBDGZ+0DCUWCA94EifchSOFxCF1E8gYpKagi0SF0uSbStZQozXHnkP3j2T/+Uth7bIx9ewddxFSWd/x9OzO/MdH/+JsAIACUAMpc7jnOSwAFgOJfzMTI2X6iUegGNy+N5U/G8XEU6psAmBARSTaHPoQLZn6VNY0tuWX9GV1oW5/Gs2gyn88fdeJHMU9Zs1wul0+3VbwxkGw+AIC0WvVNFovF41RcW1MDgGTzDcCTnIGIJWpbn3Y306kJEZEy6l33rgaA2vEMwPO0zdvaNGoinT6WbN4AgHatOHs3q6oqiu829Ihpz8QFAKF99t3NL/cWHzIxjt+74INi4yRrZ71r2NuLqqpe5MRHD4QQiOehCVcFCZAgEFEzKUvhm+b7dDpddbhir9sT/Ubx12agbYtaYrTthnzWVbBBeKdIlugoHaiy+ouy+mOLsDFje5ITL+6JRxQ9z1ZYPSMi0rY+G0J46w70xN82aKC6JUpRjK2LdMmIMNcnACa5X0VBRHRr9Tz+AvqcDyFsGw/tGUne6CYXRETK2tfs7I/a8dcKf3J+z4TrEx/8T8nmMF3SbFzj+iAmD32U9nu9Xk93Eu1XEoUyuWLsEjmT7UQMmDzMuAPmFKeiXXygXQAAAABJRU5ErkJggg==', 'iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAABXklEQVR4nO2UO07EQAyG7WVBQkg8b4LEfQAJjsPSrdi9BQXVSnQILTQcgJIO6HiIZfNRxAYzJJOEDolpHMWe/5txfkfkfzUsrXoJqIj0RERUdZ4TABZEBKstOp8AUANW5XqdxSxuAafAwIVSCNC3uAdMgO1GqF1XgDO+1shz4QCLFg9C3T2wmrtxBBzbpqcKyFIi/mrxElhuAqhfERjZxucIsdxhIj4FNmKbc23KQQbAbka83Uc3iLfLIbPQ73eLV53FayBHwNwgM6CgdM5mk3htQlUJ+RsphwkRKaQc0FtVfaS0K51Ob6dyK/oHjS16szi2mk8LtxX3IUqteA6c2PNLdFdrSHBQKj4F1iw3TtzlkPoZSMT3M1b01qUWHgL9rJsC4Dr0+5vPqbawr/ywBcAOcAdcUOHzBDIEHih/ekqHYVsJwB+bYr+B9Vai6U1cqKHWIb+a5Fbeblv3N9cHG1KjMDgV1IsAAAAASUVORK5CYII=']]
        button=tk.Button(parent,image=self.clear_icons[0],command=clear,bg=PANEL,
                         activebackground=PANEL,fg=WHITE,activeforeground=WHITE,
                         bd=0,highlightthickness=0,relief='flat',overrelief='flat',
                         padx=0,pady=0,cursor='hand2',takefocus=False)
        button.bind('<Enter>',lambda _:button.configure(image=self.clear_icons[1]))
        button.bind('<Leave>',lambda _:button.configure(image=self.clear_icons[0]))
        def update(*_):
            if self.search_text(var):
                button.place(relx=1,rely=.5,x=-5,anchor='e',width=28,height=28)
                button.lift()
            else:
                button.place_forget()
        var.trace_add('write',update)
        update()
        return button

    def search_text(self,var):
        return '' if var.get()==self.HINT else var.get()

    def rounded(self,color,outline=None,background=BG):
        img=tk.PhotoImage(width=25,height=25); img.put(background,to=(0,0,25,25))
        for y in range(25):
            for x in range(25):
                dx=max(0,6-x,x-18); dy=max(0,6-y,y-18)
                if dx*dx+dy*dy<=36:
                    img.put(outline if outline and dx*dx+dy*dy>=25 else color,(x,y))
        self.images.append(img); return img

    def setup_style(self):
        s=self.style
        self.flat_styles={}
        for name,base,hover in [('Rounded',PANEL,'#34413a'),('Primary',GREEN,ACCENT)]:
            normal=self.rounded(base); active=self.rounded(hover)
            s.element_create(name+'.surface','image',normal,('active',active),('pressed',active),('focus',active),border=7,sticky='nsew')
            s.layout(name+'.TButton',[(name+'.surface',{'sticky':'nsew','children':[('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
            s.configure(name+'.TButton',foreground=WHITE,font=(FONT,10,'bold'),padding=(12,8),anchor='center',width=0,background=BG)
            s.map(name+'.TButton',foreground=[('disabled',MUTED)])
        normal=self.rounded(PANEL); focus=self.rounded('#29352f',ACCENT)
        s.element_create('Rounded.field','image',normal,('focus',focus),border=7,sticky='nsew')
        s.layout('Rounded.TEntry',[('Rounded.field',{'sticky':'nsew','children':[('Entry.padding',{'sticky':'nsew','children':[('Entry.textarea',{'sticky':'nsew'})]})]})])
        s.configure('Rounded.TEntry',foreground=WHITE,fieldbackground=PANEL,insertcolor=WHITE,background=BG,padding=(12,9),selectbackground=ACCENT,selectforeground=WHITE)
        s.element_create('Search.field','image',normal,border=7,sticky='nsew')
        s.layout('Search.TEntry',[('Search.field',{'sticky':'nsew','children':[('Entry.padding',{'sticky':'nsew','children':[('Entry.textarea',{'sticky':'nsew'})]})]})])
        s.configure('Search.TEntry',foreground=WHITE,fieldbackground=PANEL,insertcolor=WHITE,background=BG,padding=(12,9,40,9),selectbackground=ACCENT,selectforeground=WHITE)
        s.configure('Contacts.Treeview',background=BG,fieldbackground=BG,foreground=WHITE,rowheight=43,font=(FONT,14,'bold'),borderwidth=0,bordercolor=BG,lightcolor=BG,darkcolor=BG)
        s.configure('Contacts.Treeview.Heading',background=GREEN,foreground=WHITE,font=(FONT,10,'bold'),relief='flat')
        s.map('Contacts.Treeview',background=[('selected',ACCENT)],foreground=[('selected',WHITE)])
        s.map('Contacts.Treeview.Heading',background=[('active',ACCENT)])
        self.setup_scrollbars()

    def setup_scrollbars(self):
        # Clam's compiled native elements, not stretched PNG tracks/thumbs.
        # Both orientations have an identical palette in every state.
        for orient in ('Vertical','Horizontal'):
            prefix=orient+'.Scrollbar'
            style='Dark.'+orient+'.TScrollbar'
            self.style.layout(style,[(prefix+'.trough',{'sticky':'ns' if orient=='Vertical' else 'we','children':[(prefix+'.thumb',{'sticky':'nswe'})]})])
            self.style.configure(style,background='#53695d',troughcolor=PANEL,
                                 bordercolor=PANEL,lightcolor='#53695d',darkcolor='#53695d',
                                 arrowcolor=WHITE,arrowsize=14,gripcount=0,sliderlength=24)
            colors=[('disabled','#34433b'),('pressed','#83a18f'),('active','#698576'),('!disabled','#53695d')]
            self.style.map(style,background=colors,lightcolor=colors,darkcolor=colors,
                           bordercolor=[('!disabled',PANEL)],troughcolor=[('!disabled',PANEL)])

    def scroll_tree(self,axis,*args):
        # User scroll events clear an overlay; native view updates go straight
        # to the scrollbar without additional Python state changes.
        self.clear_hover()
        (self.tree.yview if axis=='y' else self.tree.xview)(*args)

    def btn(self,parent,text,command,primary=False):
        return ttk.Button(parent,text=text,command=command,style='Primary.TButton' if primary else 'Rounded.TButton',cursor='hand2')

    def flat_button(self,parent,text,command,bg=None,hover=None,size=11,width=None,padx=8,pady=4,anchor='center',fg=WHITE):
        style=self.flat_style(bg,hover,size,width,padx,pady,anchor,fg)
        return ttk.Button(parent,text=text,command=command,style=style,cursor='hand2')

    def flat_style(self,bg=None,hover=None,size=11,width=None,padx=8,pady=4,anchor='center',fg=WHITE):
        bg=bg or PANEL; hover=hover or ACCENT
        key=(bg,hover,size,padx,pady,anchor,fg,width)
        if key not in self.flat_styles:
            name='Flat'+str(len(self.flat_styles)); style=name+'.TButton'
            normal=self.rounded(bg,background=bg); active=self.rounded(hover,background=bg)
            self.style.element_create(name+'.surface','image',normal,('pressed',active),('active',active),border=7,sticky='nsew')
            self.style.layout(style,[(name+'.surface',{'sticky':'nsew','children':[('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
            self.style.configure(style,foreground=fg,font=(FONT,size,'bold'),padding=(padx,pady),anchor=anchor,background=bg,width=width or 0)
            self.style.map(style,foreground=[('disabled',MUTED)])
            self.flat_styles[key]=style
        return self.flat_styles[key]

    def icon_button(self,parent,text,command,bg=None,hover=None,size=13,width=2):
        return self.flat_button(parent,text,command,bg=bg or PANEL,hover=hover or ACCENT,size=size,width=width,padx=6,pady=6)

    def menu(self,parent):
        return tk.Menu(parent,tearoff=False,bg=PANEL,fg=WHITE,activebackground=ACCENT,activeforeground=WHITE,font=(FONT,11,'bold'),borderwidth=1)

    def favorites(self):
        return self.prefs.groups['Favorites']

    def tab_scroll(self):
        self.tabs_canvas.configure(scrollregion=self.tabs_canvas.bbox('all'))

    def render_tabs(self):
        for w in self.tabs_inner.winfo_children(): w.destroy()
        for group in ['All Contacts',*self.prefs.groups]:
            button=self.btn(self.tabs_inner,group,lambda g=group:self.select_group(g),group==self.group); button.pack(side='left',padx=(0,6))
            if group!='All Contacts': button.bind('<Button-3>',lambda e,g=group:self.group_menu(e,g))
        self.flat_button(self.tabs_inner,self.PLUS,self.new_group,bg=BG,hover=ACCENT,size=23,padx=10,pady=1).pack(side='left')
        self.register_search_input(self.tabs_inner)
        self.tab_scroll()

    def select_group(self,group):
        self.group=group; self.hover_action_row=None; self.render_tabs(); self.render()

    def new_group(self):
        name=self.prompt('New group','Enter a name for your new group:')
        if name is None or not name.strip(): return
        if self.safe(lambda:self.prefs.add_group(name)) is True: self.select_group(name.strip())
        else: self.toast('Duplicate Found')

    def go_all(self):
        self.manager_text_target=None
        self.query.set(self.HINT); self.select_group('All Contacts')

    def group_menu(self,e,group):
        menu=self.menu(self.root)
        menu.add_command(label='Clear Favorites' if group=='Favorites' else 'Delete Group',foreground=RED,command=lambda:self.delete_group(group))
        try: menu.tk_popup(e.x_root,e.y_root)
        finally: menu.grab_release()

    def delete_group(self,group):
        if group not in self.prefs.groups: return
        text=('Clear all Speed Dial favorites?' if group=='Favorites' else f'Are you sure you want to delete the group "{group}"?')+'\n\nYour contacts will not be deleted.'
        if not self.confirm('Remove group',text): return
        if not self.safe(lambda:(self.prefs.change(lambda: self.prefs.groups['Favorites'].clear() if group=='Favorites' else self.prefs.groups.pop(group)),True)[1]): return
        if self.group==group and group!='Favorites': self.group='All Contacts'
        self.render_tabs(); self.render(); self.render_dock(); self.toast('Favorites cleared' if group=='Favorites' else 'Group deleted')

    def safe(self,fn):
        try: return fn()
        except (OSError,ValueError,KeyError) as e:
            self.alert('Contacts Manager',str(e),parent=self.root); return None

    def toast(self,text):
        if self.toast_job: self.root.after_cancel(self.toast_job)
        self.notice.configure(text=text); self.dock_notice.configure(text=text)
        self.toast_job=self.root.after(3000,self.clear_toast)

    def clear_toast(self):
        self.notice.configure(text=''); self.dock_notice.configure(text=''); self.toast_job=None

    def is_in_group(self, group, cid):
        contact=self.contact_by_id.get(cid)
        return bool(set(contact.get('member_ids',(cid,)) if contact else (cid,)) & set(self.prefs.groups.get(group, [])))

    def current_action_mode(self, cid):
        fav = self.is_in_group('Favorites', cid)
        if self.group == 'Favorites':
            return 'remove-favorite' if fav else 'add-favorite'
        if self.group != 'All Contacts':
            return 'remove-group' if self.is_in_group(self.group, cid) else 'add-group'
        return 'remove-favorite' if fav else 'add-favorite'

    def current_action_text(self, cid, hovered=False):
        mode=self.current_action_mode(cid)
        if mode == 'remove-favorite':
            return self.MINUS if hovered else self.STAR
        if mode == 'remove-group':
            return self.MINUS if hovered else self.PERSON
        if hovered: return self.PERSON if mode=='add-group' else self.STAR
        return self.PLUS

    def name_prefix(self, cid):
        if self.group == 'Favorites' or self.is_in_group('Favorites', cid):
            return self.STAR + '  '
        if self.group not in ('All Contacts','Favorites') and self.is_in_group(self.group, cid):
            return self.PERSON + '  '
        return ''

    def visible_contacts(self):
        ids=set(self.prefs.groups.get(self.group,[])) if self.group!='All Contacts' else None
        q=self.search_text(self.query)
        visible=[]
        for c in self.contacts:
            if ids is not None and not ids.intersection(c.get('member_ids',(c['id'],))): continue
            if not matches(c,q): continue
            visible.append(c)
        def sort_value(c):
            if self.sort_key=='phone':
                text=format_phone(c['phones'][0]) if c['phones'] else ''
                if text.startswith('+1 '): text=text[3:]
                return re.sub(r'\D','',text)
            return c.get(self.sort_key,'').casefold()
        present=[c for c in visible if sort_value(c)]
        missing=[c for c in visible if not sort_value(c)]
        return sorted(present,key=lambda c:(sort_value(c),c['name'].casefold()),reverse=self.sort_reverse)+missing

    def update_headings(self):
        for key,label in [('name','Name'),('company','Company'),('phone','Phone')]:
            self.tree.heading(key,text=label+('  ▼' if self.sort_reverse else '  ▲') if key==self.sort_key else label)

    def sort_by(self,key):
        self.sort_reverse=not self.sort_reverse if self.sort_key==key else False
        self.sort_key=key; self.update_headings(); self.render(); self.tree.yview_moveto(0)

    def render(self):
        if not hasattr(self,'tree'): return
        self.clear_hover(); old=self.tree.selection(); view=self.tree.yview(); self.tree.delete(*self.tree.get_children()); self.number_rows={}
        for n,c in enumerate(self.visible_contacts()):
            cid=c['id']; action=self.current_action_text(cid); multi=len(c['phones'])>1
            arrow=('▼  ' if cid in self.expanded_contacts else '▶  ') if multi else ''
            phone=f'{len(c["phones"])} numbers' if multi else aligned_phone(c['phones'][0]) if c['phones'] else ''
            stripe='even' if n%2==0 else 'odd'
            self.tree.insert('','end',iid=cid,values=(arrow+self.name_prefix(cid)+c['name'],c['company'],phone,action),tags=(stripe,))
            if multi and cid in self.expanded_contacts:
                for i,line in enumerate(c['lines']):
                    iid=f'line:{cid}:{i}'; self.number_rows[iid]=dict(c,phones=[line['number']])
                    self.tree.insert('','end',iid=iid,values=('    ↳ '+(' / '.join(line['labels']) or 'Phone'),'',aligned_phone(line['number']),'') ,tags=(stripe,))
        if old and self.tree.exists(old[0]) and old[0] not in self.number_rows: self.tree.selection_set(old[0])
        if view: self.tree.yview_moveto(view[0])

    def clear_hover(self):
        if self.hover_row is None and self.hover_action_row is None: return
        row=self.hover_row
        self.hover_row=None; self.hover_action_row=None
        if row and self.tree.exists(row):
            self.tree.item(row,tags=self.hover_original_tags)
        self.hover_original_tags=()
        if self.hover_overlay is not None: self.hover_overlay.place_forget()
        if self.hover_resize_binding is not None:
            self.tree.unbind('<Configure>',self.hover_resize_binding)
            self.hover_resize_binding=None

    def tree_motion(self,e):
        self.update_tree_hover(e.x,e.y)

    def update_tree_hover(self,x,y):
        row=self.tree.identify_row(y) if self.tree.identify_region(x,y)=='cell' else ''
        action=row if row and row not in self.number_rows and self.tree.identify_column(x)=='#4' else None
        if row==self.hover_row and action==self.hover_action_row: return
        # Only update the old and new rows; don't rebuild the list on motion.
        if row!=self.hover_row:
            self.clear_hover()
            if row:
                self.hover_row=row; self.hover_original_tags=self.tree.item(row,'tags')
                tag='hover-even' if 'even' in self.hover_original_tags else 'hover-odd'
                self.tree.item(row,tags=(tag,))
                if self.hover_resize_binding is None:
                    self.hover_resize_binding=self.tree.bind('<Configure>',lambda e:self.clear_hover(),add='+')
        if not action:
            self.hover_action_row=None; self.hover_overlay.place_forget(); return
        bbox=self.tree.bbox(action,'action')
        if not bbox: return
        x,y,w,h=bbox
        bg=ACCENT if action in self.tree.selection() else ROW_HOVER if 'even' in self.hover_original_tags else ALT_HOVER
        mode=self.current_action_mode(action)
        self.hover_action_row=action
        self.hover_overlay.configure(bg=bg,fg=RED if mode.startswith('remove') else WHITE,text=self.current_action_text(action,hovered=True))
        self.hover_overlay.place(x=x,y=y,width=w,height=h)

    def tree_leave(self,e):
        # Defer until Tk has finished crossing between tree and child overlay.
        if self.hover_leave_job is None:
            self.hover_leave_job=self.root.after_idle(self.check_tree_pointer)

    def check_tree_pointer(self):
        self.hover_leave_job=None
        if self.closing: return
        x,y=self.root.winfo_pointerxy()
        widget=self.root.winfo_containing(x,y)
        if widget==self.hover_overlay: return
        if widget==self.tree:
            self.update_tree_hover(x-self.tree.winfo_rootx(),y-self.tree.winfo_rooty())
        else: self.clear_hover()

    def overlay_wheel(self,e):
        self.clear_hover()
        direction=-1 if getattr(e,'num',0)==4 or getattr(e,'delta',0)>0 else 1
        self.tree.yview_scroll(direction,'units')
        return 'break'

    def hover_click(self,e):
        cid=self.hover_action_row; self.clear_hover()
        c=next((c for c in self.contacts if c['id']==cid),None)
        if c: self.perform_row_action(c)

    def perform_row_action(self, c):
        mode=self.current_action_mode(c['id'])
        if mode == 'remove-favorite':
            self.remove_group('Favorites', c)
        elif mode == 'remove-group':
            self.remove_group(self.group, c)
        elif mode == 'add-group':
            self.add_group(self.group, c)
        else:
            self.add_group('Favorites', c)

    def selected(self):
        ids=self.tree.selection()
        if ids and ids[0] in self.number_rows: return self.number_rows[ids[0]]
        return next((c for c in self.contacts if ids and c['id']==ids[0]),None)

    def tree_click(self,e):
        if self.tree.identify_region(e.x,e.y)!='cell': return
        cid=self.tree.identify_row(e.y); col=self.tree.identify_column(e.x)
        c=next((c for c in self.contacts if c['id']==cid),None)
        if c and col=='#4': self.perform_row_action(c)
        elif c and col in ('#1','#3') and len(c['phones'])>1:
            if cid in self.expanded_contacts: self.expanded_contacts.remove(cid)
            else: self.expanded_contacts.add(cid)
            self.render()

    def tree_double(self,e):
        if self.tree.identify_region(e.x,e.y)=='cell' and self.tree.identify_column(e.x)!='#4':
            c=self.selected()
            if c and (len(c['phones'])<=1 or self.tree.identify_column(e.x)=='#2'): self.selected_call()

    def selected_call(self):
        c=self.selected()
        if c: self.call(c,self.root)

    def add_group(self,group,c):
        ids=c.get('member_ids',(c['id'],))
        if set(ids).intersection(self.prefs.groups[group]):
            self.toast('Duplicate Found'); return
        def add():
            self.prefs.change(lambda:self.prefs.groups[group].extend(i for i in ids if i not in self.prefs.groups[group]))
            return True
        if self.safe(add): self.render(); self.render_dock(); self.toast(f'Added to {group}')

    def remove_group(self,group,c,parent=None):
        if parent is None: parent=self.dock if self.expanded and self.dock.winfo_ismapped() else self.root
        if self.confirm('Remove from group',f'Are you sure you want to remove "{c["name"]}" from "{group}"?',parent=parent):
            ids=set(c.get('member_ids',(c['id'],)))
            def remove():
                self.prefs.change(lambda:self.prefs.groups.__setitem__(group,[i for i in self.prefs.groups[group] if i not in ids]))
                return True
            if self.safe(remove): self.render(); self.render_dock(); self.toast(f'Removed from {group}')

    def context(self,e):
        cid=self.tree.identify_row(e.y)
        if not cid:return
        self.tree.selection_set(cid); c=self.selected(); m=self.menu(self.root)
        if not c: m.destroy(); return
        self.add_call_menu_item(m,c,self.root,number_only=cid in self.number_rows)
        if cid in self.number_rows:
            try: m.tk_popup(e.x_root,e.y_root)
            finally: m.grab_release()
            return
        m.add_separator()
        if len(c.get('members',[]))>1:
            m.add_command(label='Keep original contacts separate',command=lambda:self.set_separate(c,True)); m.add_separator()
        elif c['id'] in self.prefs.current.get('separate_ids',[]):
            m.add_command(label='Allow automatic grouping',command=lambda:self.set_separate(c,False)); m.add_separator()
        m.add_command(label=f'{self.STAR}  Favorite',command=lambda:self.add_group('Favorites',c)); groups=self.menu(m)
        for g in self.prefs.groups: groups.add_command(label=g,command=lambda g=g:self.add_group(g,c))
        m.add_cascade(label=f'{self.PERSON}  Group',menu=groups); m.add_command(label='✎  Edit Contact',command=lambda:self.edit(c)); removes=self.menu(m)
        memberships=[g for g in self.prefs.groups if self.is_in_group(g,cid)]
        for g in memberships: removes.add_command(label=g,command=lambda g=g:self.remove_group(g,c))
        if not memberships: removes.add_command(label='Not in any groups',state='disabled')
        m.add_cascade(label=f'{self.MINUS}  Remove',menu=removes,foreground=WHITE,activeforeground=RED,activebackground='#30352f'); m.add_separator(); m.add_command(label='Delete User',foreground=RED,command=lambda:self.delete(c))
        try: m.tk_popup(e.x_root,e.y_root)
        finally: m.grab_release()

    def add_call_menu_item(self,menu,contact,parent,number_only=False):
        menu.add_command(label='☎  Call number' if number_only else '☎  Call',
                         command=lambda:self.call(contact,parent),
                         state='normal' if contact.get('phones') else 'disabled')

    def speed_context(self,event,contact,parent,number_only=False):
        menu=self.menu(parent)
        self.add_call_menu_item(menu,contact,parent,number_only)
        # Keep the floating panel open while its context menu owns the focus.
        self.modal+=1
        released=False
        def release(_=None):
            nonlocal released
            if released: return
            released=True
            self.modal-=1
            if not self.closing: self.root.after(100,menu.destroy)
        menu.bind('<Unmap>',release,add='+')
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.grab_release()
            if not menu.winfo_ismapped(): release()
        return 'break'

    def set_separate(self,c,separate):
        ids=set(c.get('member_ids',(c['id'],)))
        old=set(self.prefs.current.get('separate_ids',[]))
        new=old | ids if separate else old-ids
        def save():
            self.prefs.change(lambda:self.prefs.current.update({'separate_ids':sorted(new)}))
            return True
        if self.safe(save): self.apply_preferences(); self.toast('Contact grouping updated')

    def dialog_window(self,title,parent):
        w=tk.Toplevel(parent); w.withdraw(); w.title(title); w.configure(bg=BG); w.transient(parent); w.resizable(False,False)
        tk.Label(w,text=title,bg=GREEN,fg=WHITE,font=(FONT,15,'bold'),anchor='w',padx=18,pady=12).pack(fill='x')
        return w

    def run_dialog(self,w,parent,center=False,focus=None,near=None):
        # Position near the pointer's current monitor; center edit forms in their owner.
        w.update_idletasks(); width=w.winfo_reqwidth(); height=w.winfo_reqheight()
        if center and parent.winfo_ismapped():
            x=parent.winfo_rootx()+(parent.winfo_width()-width)//2; y=parent.winfo_rooty()+(parent.winfo_height()-height)//2
        else:
            px,py=near or self.root.winfo_pointerxy(); x=px-width+55; y=py-height+30
        left,top,right,bottom=self.monitor_bounds(parent,x+width//2,y+height//2)
        x=max(left,min(x,right-width)); y=max(top,min(y,bottom-height))
        # Absolute positions on negative-coordinate monitors use signed offsets.
        w.geometry(f'+{x}+{y}' if x>=0 and y>=0 else f'{x:+d}{y:+d}')
        previous=self.root.grab_current(); self.modal+=1
        escaped=False
        def cancel_escape(event):
            nonlocal escaped
            escaped=True
            w.destroy()
            return 'break'
        try:
            w.deiconify(); w.lift(); w.wait_visibility()
            if os.name=='nt':
                try:
                    u=ctypes.windll.user32; from ctypes import wintypes
                    u.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT]; u.GetAncestor.restype=wintypes.HWND
                    u.SetWindowPos.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
                    u.SetWindowPos(u.GetAncestor(w.winfo_id(),2),None,x,y,0,0,0x0001|0x0004|0x0010)
                except (OSError,AttributeError): pass
            w.grab_set(); (focus or w).focus_force(); w.bind('<Escape>',cancel_escape); w.wait_window()
        finally:
            self.modal-=1
            if previous and previous.winfo_exists(): previous.grab_set()
            if parent.winfo_exists() and parent.winfo_ismapped():
                parent.focus_force()
                if escaped and parent is self.root and not self.modal:
                    self.manager_escape()

    def monitor_bounds(self,parent,x,y):
        if os.name=='nt':
            from ctypes import wintypes
            class MonitorInfo(ctypes.Structure):
                _fields_=[('cbSize',wintypes.DWORD),('rcMonitor',wintypes.RECT),('rcWork',wintypes.RECT),('dwFlags',wintypes.DWORD)]
            try:
                u=ctypes.windll.user32; u.MonitorFromPoint.argtypes=[wintypes.POINT,wintypes.DWORD]; u.MonitorFromPoint.restype=wintypes.HMONITOR
                mi=MonitorInfo(); mi.cbSize=ctypes.sizeof(mi)
                if u.GetMonitorInfoW(u.MonitorFromPoint(wintypes.POINT(x,y),2),ctypes.byref(mi)):
                    r=mi.rcWork; return r.left,r.top,r.right,r.bottom
            except (AttributeError,OSError): pass
        return 0,0,parent.winfo_screenwidth(),parent.winfo_screenheight()-30

    def confirm(self,title,text,parent=None,**_):
        parent=parent or self.root; w=self.dialog_window(title,parent); result=[False]
        tk.Label(w,text=text,wraplength=380,justify='left',anchor='w',fg=WHITE,bg=BG,font=(FONT,11,'bold'),padx=18,pady=18).pack(fill='x')
        buttons=tk.Frame(w,bg=BG); buttons.pack(fill='x',padx=16,pady=(0,14))
        def yes(): result[0]=True; w.destroy()
        yes_button=self.flat_button(buttons,'Yes',yes,bg=BG,hover='#643c39',fg=RED,size=11); yes_button.pack(side='right',padx=(8,0))
        no=self.btn(buttons,'No',w.destroy,True); no.pack(side='right'); self.run_dialog(w,parent,focus=no); return result[0]

    def alert(self,title,text,parent=None,**_):
        parent=parent or self.root; w=self.dialog_window(title,parent)
        tk.Label(w,text=text,wraplength=400,justify='left',fg=WHITE,bg=BG,font=(FONT,11),padx=18,pady=18).pack(fill='x')
        b=self.btn(w,'OK',w.destroy,True); b.pack(anchor='e',padx=16,pady=(0,14)); self.run_dialog(w,parent,focus=b)

    def prompt(self,title,text,parent=None,initialvalue=''):
        parent=parent or self.root; w=self.dialog_window(title,parent); result=[None]; var=tk.StringVar(value=initialvalue)
        tk.Label(w,text=text,wraplength=360,justify='left',fg=WHITE,bg=BG,font=(FONT,11,'bold'),padx=18,pady=12).pack(fill='x')
        entry=ttk.Entry(w,textvariable=var,style='Rounded.TEntry',width=36,font=(FONT,12)); entry.pack(fill='x',padx=18,pady=(0,12))
        buttons=tk.Frame(w,bg=BG); buttons.pack(fill='x',padx=16,pady=(0,14))
        def ok(): result[0]=var.get(); w.destroy()
        self.btn(buttons,'OK',ok,True).pack(side='right'); self.btn(buttons,'Cancel',w.destroy).pack(side='right',padx=(0,8)); entry.bind('<Return>',lambda e:ok()); entry.selection_range(0,'end')
        self.run_dialog(w,parent,focus=entry); return result[0]

    def edit(self,c):
        if len(c.get('members',[]))>1:
            records=c['members']; options=[(f'{r["name"]} • {r.get("source", "local")} • '+', '.join(format_phone(n) for n in r['phones']),r) for r in records]
            c=self.choose('Edit original contact',options,self.root)
            if c is None: return
        w=self.dialog_window('Edit Contact',self.root); entries={}
        tk.Label(w,text='Local contact edits (source is unchanged)',bg=BG,fg=MUTED,font=(FONT,10,'bold')).pack(padx=18,pady=10)
        for key,label,value in [('name','Name',c['name']),('company','Company',c['company']),('phones','Phone numbers (separate with semicolons)','; '.join(c['phones'])),('email','Email',c['email'])]:
            tk.Label(w,text=label,bg=BG,fg=WHITE,font=(FONT,10,'bold'),anchor='w').pack(fill='x',padx=18)
            var=tk.StringVar(value=value); entries[key]=var; ttk.Entry(w,textvariable=var,style='Rounded.TEntry',width=44).pack(fill='x',padx=18,pady=(2,9))
        def save():
            values={k:v.get().strip() for k,v in entries.items()}; values['phones']=[p.strip() for p in values['phones'].split(';') if p.strip()]
            values['quick_name']=values['name']
            if not values['name']: self.alert('Edit Contact','A name is required.',parent=w); return
            if self.safe(lambda:(self.prefs.edit(c['id'],values),True)[1]): w.destroy(); self.apply_preferences(); self.toast('Contact updated locally')
        buttons=tk.Frame(w,bg=BG); buttons.pack(fill='x',padx=18,pady=(8,16)); self.btn(buttons,'Cancel',w.destroy).pack(side='right'); self.btn(buttons,'Save Changes',save,True).pack(side='right',padx=(0,8))
        self.run_dialog(w,self.root,center=True)

    def delete(self,c):
        ids=set(c.get('member_ids',(c['id'],)))
        if self.confirm('Delete User',f'Are you sure you want to permanently remove "{c["name"]}" from Contacts Manager?\n\nThis hides {len(ids)} original record(s) locally and removes their group memberships. Outlook and imported source files are not deleted.',icon='warning',parent=self.root):
            def exclude():
                def change():
                    for cid in ids:
                        if cid not in self.prefs.current['excluded']: self.prefs.current['excluded'].append(cid)
                        self.prefs.current['edits'].pop(cid,None)
                    for members in self.prefs.groups.values(): members[:]=[i for i in members if i not in ids]
                self.prefs.change(change)
                return True
            if self.safe(exclude): self.apply_preferences(); self.toast('Contact removed from manager')

    def restore_removed(self):
        if self.confirm('Restore contacts','Restore all locally removed contacts for this profile? Groups are not restored.',parent=self.root): self.safe(self.prefs.restore); self.apply_preferences()

    def apply_preferences(self):
        self.unmerged_contacts=self.prefs.apply(self.raw_contacts); self.contacts=merge_contacts(self.unmerged_contacts,self.prefs.current.get('separate_ids',[])); self.contact_by_id={c['id']:c for c in self.contacts}; self.update_info(); self.render(); self.render_dock()

    def choose(self,title,options,parent):
        w=self.dialog_window(title,parent); result=[None]
        panel=tk.Frame(w,bg=BG); panel.pack(fill='both',expand=True,padx=16,pady=10)
        items=tk.Listbox(panel,bg=PANEL,fg=WHITE,selectbackground=ACCENT,selectforeground=WHITE,font=(FONT,11,'bold'),height=min(8,max(2,len(options))),width=48,bd=0,highlightthickness=0)
        scroll=ttk.Scrollbar(panel,command=items.yview,style='Dark.Vertical.TScrollbar'); scroll.pack(side='right',fill='y'); items.pack(side='left',fill='both',expand=True); items.configure(yscrollcommand=scroll.set)
        for label,_ in options: items.insert('end',label)
        def ok():
            selected=items.curselection()
            if selected: result[0]=options[selected[0]][1]; w.destroy()
        items.selection_set(0); items.bind('<Double-1>',lambda e:ok()); items.bind('<Return>',lambda e:ok())
        buttons=tk.Frame(w,bg=BG); buttons.pack(fill='x',padx=16,pady=(0,14)); self.btn(buttons,'Select',ok,True).pack(side='right'); self.btn(buttons,'Cancel',w.destroy).pack(side='right',padx=(0,8))
        self.run_dialog(w,parent,focus=items); return result[0]

    def build_keypad(self,parent):
        keypad_heading=tk.Frame(parent,bg=PANEL); keypad_heading.pack(fill='x',pady=(0,4))
        tk.Label(keypad_heading,text='Dial Pad',bg=PANEL,fg=WHITE,font=(FONT,15,'bold'),anchor='w').pack(side='left')
        self.keypad_value=tk.StringVar(master=parent)
        entry=tk.Entry(parent,textvariable=self.keypad_value,bg=BG,fg=WHITE,insertbackground=WHITE,
                       relief='flat',bd=0,highlightthickness=0,font=(FONT,14,'bold'),justify='center',width=1)
        self.keypad_entry=entry
        entry.pack(fill='x',ipady=4,pady=(0,3))
        hint=tk.Label(keypad_heading,text='Enter a full phone number',bg=PANEL,fg=MUTED,font=(FONT,9,'bold'),wraplength=175,justify='right')
        hint.pack(side='right'); self.keypad_hint=hint
        def append(char):
            if entry.selection_present(): entry.delete('sel.first','sel.last')
            entry.insert('insert',char); self.keypad_focus()
        def backspace():
            if entry.selection_present(): entry.delete('sel.first','sel.last')
            elif entry.index('insert')>0: entry.delete(entry.index('insert')-1)
            self.keypad_focus()
        def clear():
            self.keypad_value.set(''); self.keypad_focus()
        def submit(event=None):
            try: number=manual_number(self.keypad_value.get())
            except ValueError:
                hint.configure(text='Enter a valid full phone number',fg=RED); self.keypad_focus(); return 'break'
            self.call({'name':number,'phones':[number]},self.root)
            return 'break'
        self.keypad_value.trace_add('write',lambda *_:hint.configure(text='Enter a full phone number',fg=MUTED))
        keys=tk.Frame(parent,bg=PANEL); keys.pack(fill='x',pady=(0,5))
        self.keypad_keys={}
        for col in range(3): keys.columnconfigure(col,weight=1,uniform='keys')
        for i,char in enumerate('123456789+0⌫'):
            cmd=backspace if char=='⌫' else lambda ch=char:append(ch)
            b=self.flat_button(keys,char,cmd,bg=ROW,hover=ACCENT,size=15,padx=2,pady=0)
            b.grid(row=i//3,column=i%3,sticky='ew',padx=2,pady=1); self.keypad_keys[char]=b
        controls=tk.Frame(parent,bg=PANEL); controls.pack(fill='x')
        self.keypad_clear=self.flat_button(controls,'Clear',clear,bg=PANEL,hover=ROW_HOVER,size=10,padx=6,pady=3)
        self.keypad_clear.pack(side='left')
        self.keypad_call=self.flat_button(controls,'☎  Call',submit,bg=GREEN,hover=ACCENT,size=11,padx=8,pady=3)
        self.keypad_call.pack(side='right',fill='x',expand=True,padx=(8,0))
        entry.bind('<Return>',submit); entry.bind('<KP_Enter>',submit)

    def dock_submit(self,event=None):
        # Only complete numeric input becomes a call. Names, partial numbers,
        # and other search strings remain ordinary search queries.
        try: number=manual_number(self.search_text(self.dock_query))
        except ValueError: return 'break'
        self.call({'name':number,'phones':[number]},self.dock)
        return 'break'

    def call(self,c,parent):
        self.modal+=1
        try:
            phones=c['phones']
            if not phones: self.alert('Call','No number on this contact.',parent=parent); return
            number=phones[0]
            if len(phones)>1:
                number=self.choose('Choose number',[((' / '.join(line['labels'])+' — ' if line['labels'] else '')+format_phone(line['number']),line['number']) for line in c.get('lines',[{'number':n,'labels':[]} for n in phones])],parent)
                if number not in phones:return
            if self.demo: self.alert('Demo',f'Would open Teams for {c["name"]}\n{number}\nNo actual call placed.',parent=parent); return
            try: url=call_url(number)
            except ValueError as e: self.alert('Call',str(e),parent=parent); return
            if not webbrowser.open(url): self.alert('Call','Could not open the Teams link.',parent=parent)
        finally:
            self.modal-=1

    def workarea(self):
        if os.name=='nt':
            from ctypes import wintypes
            rect=wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0): return rect.right,rect.bottom
        return self.root.winfo_screenwidth(),self.root.winfo_screenheight()-45

    def dock_action_button(self,parent,rowbg,c,fav):
        command=(lambda:self.remove_group('Favorites',c,parent=parent.winfo_toplevel())) if fav else (lambda:self.add_group('Favorites',c))
        return self.flat_button(parent,self.STAR if fav else self.PLUS,command,bg=rowbg,hover=rowbg,size=21,width=2,padx=2,pady=2)

    def bind_dock_row_hover(self,row,info,top,sub,button,rowbg,fav):
        # Row highlighting follows the pointer across child widgets without
        # flashing or rebuilding the contact list. The action gets its own glyph.
        hoverbg=ROW_HOVER if rowbg==ROW else ALT_HOVER
        def paint(active,action=False):
            color=hoverbg if active else rowbg
            for widget in (row,info,top,sub): widget.configure(bg=color)
            text=(self.MINUS if fav else self.STAR) if action else (self.STAR if fav else self.PLUS)
            button.configure(text=text,style=self.flat_style(bg=color,hover=('#344b3d' if action else color),size=21,width=2,padx=2,pady=2,fg=RED if action and fav else WHITE))
        def check():
            if not row.winfo_exists(): return
            x,y=self.root.winfo_pointerxy(); widget=self.root.winfo_containing(x,y)
            if widget in (row,info,top,sub,button): paint(True,widget==button)
            else: paint(False)
        def enter(e): paint(True,e.widget==button)
        def leave(e): self.root.after_idle(check)
        for widget in (row,info,top,sub,button):
            widget.bind('<Enter>',enter,add='+'); widget.bind('<Leave>',leave,add='+')

    @staticmethod
    def dock_sort_key(contact):
        return ((contact.get('quick_name') or contact['name']).strip().casefold(),
                contact['name'].casefold(), contact['id'])

    @staticmethod
    def dock_fit(text, font, width=230):
        # Keep a two-line row even for unusually long names or numbers.
        if font.measure(text)<=width: return text
        suffix='…'
        while text and font.measure(text+suffix)>width: text=text[:-1]
        return text.rstrip()+suffix

    def build_sidebar_favorites(self,parent):
        section=tk.Frame(parent,bg=PANEL); section.pack(fill='both',expand=True,pady=(10,0))
        tk.Label(section,text='Speed Dial',bg=PANEL,fg=WHITE,font=(FONT,15,'bold'),anchor='w').pack(fill='x',pady=(0,5))
        body=tk.Frame(section,bg=PANEL); body.pack(fill='both',expand=True)
        self.sidebar_canvas=tk.Canvas(body,bg=PANEL,highlightthickness=0,height=1,width=1)
        scrollbar=ttk.Scrollbar(body,orient='vertical',style='Dark.Vertical.TScrollbar',takefocus=False,command=self.sidebar_canvas.yview)
        scrollbar.pack(side='right',fill='y'); self.sidebar_canvas.pack(side='left',fill='both',expand=True)
        self.sidebar_canvas.configure(yscrollcommand=scrollbar.set)
        self.sidebar_inner=tk.Frame(self.sidebar_canvas,bg=PANEL)
        item=self.sidebar_canvas.create_window((0,0),window=self.sidebar_inner,anchor='nw')
        self.sidebar_inner.bind('<Configure>',lambda e:self.sidebar_canvas.configure(scrollregion=self.sidebar_canvas.bbox('all')))
        self.sidebar_canvas.bind('<Configure>',lambda e:self.sidebar_canvas.itemconfigure(item,width=e.width))
        self.sidebar_canvas.bind('<MouseWheel>',self.sidebar_wheel)
        self.sidebar_canvas.bind('<Button-4>',self.sidebar_wheel); self.sidebar_canvas.bind('<Button-5>',self.sidebar_wheel)

    def sidebar_wheel(self,e):
        self.sidebar_canvas.yview_scroll(-1 if getattr(e,'num',0)==4 or getattr(e,'delta',0)>0 else 1,'units')
        return 'break'

    def favorite_contacts(self):
        fav=set(self.favorites())
        return sorted((c for c in self.contacts if fav.intersection(c.get('member_ids',(c['id'],)))),key=self.dock_sort_key)

    def render_sidebar(self):
        if not hasattr(self,'sidebar_inner'): return
        items=self.favorite_contacts()
        signature=(self.profile,items,frozenset(self.expanded_sidebar_contacts))
        if signature==self.sidebar_signature: return
        self.sidebar_signature=signature
        pos=self.sidebar_canvas.yview()[0]
        self.render_speed_rows(self.sidebar_inner,items,self.expanded_sidebar_contacts,self.toggle_sidebar_contact,self.root,PANEL,limit=len(items))
        def bind_wheel(widget):
            for event in ('<MouseWheel>','<Button-4>','<Button-5>'): widget.bind(event,self.sidebar_wheel,add='+')
            for child in widget.winfo_children(): bind_wheel(child)
        bind_wheel(self.sidebar_inner)
        self.register_search_input(self.sidebar_inner)
        self.root.after_idle(lambda:self.sidebar_canvas.yview_moveto(pos) if not self.closing else None)

    def toggle_sidebar_contact(self,c):
        cid=c['id']
        if cid in self.expanded_sidebar_contacts: self.expanded_sidebar_contacts.remove(cid)
        else: self.expanded_sidebar_contacts.add(cid)
        self.render_sidebar()

    def render_dock(self):
        if not hasattr(self,'inner'): return
        q=self.search_text(self.dock_query).strip()
        items=sorted((c for c in self.contacts if matches(c,q)),key=self.dock_sort_key) if q else self.favorite_contacts()
        self.bar_items=items; self.bar_query=q
        self.dock_title_button.configure(text=f'{"Search results" if q else "Favorites"}  •  {len(items)} contacts')
        self.render_bar()
        self.render_speed_rows(self.inner,items,self.expanded_dock_contacts,self.toggle_dock_contact,self.dock,GREEN,q,wide=True)
        self.canvas.yview_moveto(0)
        self.render_sidebar()

    def render_bar(self,width=None):
        if not hasattr(self,'dock_row_height') or self.closing:return
        width=self.bar_results.winfo_width() if width is None else width
        # Fit whole cards only. On narrower displays, the arrow still exposes
        # all matches. No manager window resize binding is involved.
        card_width=max(225,self.dock_name_font.measure('MMMMMMMMMM')+65)
        count=max(0,width//(card_width+4))
        if len(self.bar_items)>count:
            count=max(0,(width-44)//(card_width+4))
        if count==0 and width>=170 and self.bar_items:
            card_width=width-(44 if len(self.bar_items)>1 else 4)-4
            if card_width>=120: count=1
        visible=self.bar_items[:count]
        fav=set(self.favorites())
        signature=(card_width,self.bar_query,len(self.bar_items),visible,tuple(sorted(fav)))
        if signature==self.bar_signature:return
        self.bar_signature=signature
        for child in self.bar_results.winfo_children(): child.destroy()
        self.bar_cards=[]
        if visible:
            self.render_speed_rows(self.bar_results,visible,set(),self.open_bar_contact,self.dock,GREEN,self.bar_query,limit=len(visible),compact_width=card_width)
            self.bar_cards=list(self.bar_results.winfo_children())
        if not self.bar_items:
            tk.Label(self.bar_results,text='No matches' if self.bar_query else 'Favorites will appear here',bg=GREEN,fg=MUTED,font=(FONT,10,'bold'),anchor='w').pack(side='left',fill='both',expand=True,padx=5)
        elif len(self.bar_items)>len(visible):
            more=self.flat_button(self.bar_results,f'+{len(self.bar_items)-len(visible)}',self.expand_dock,bg=GREEN,hover=ACCENT,size=10,padx=3,pady=2)
            more.pack(side='left',fill='y',padx=(2,0))

    def open_bar_contact(self,c):
        # A multi-number card opens its existing labeled number rows, never
        # silently chooses an arbitrary line.
        self.expanded_dock_contacts.add(c['id'])
        self.render_dock()
        self.expand_dock()
        def reveal():
            if self.closing or not self.expanded:return
            row=next((w for w in self.inner.winfo_children() if getattr(w,'contact_id',None)==c['id']),None)
            if row is not None:
                self.canvas.yview_moveto(row.winfo_y()/max(1,self.inner.winfo_height()))
        self.root.after_idle(reveal)

    def render_speed_rows(self,inner,items,expanded,toggle,parent,background,q='',limit=150,compact_width=None,wide=False):
        for w in inner.winfo_children(): w.destroy()
        fav=set(self.favorites())
        for i,c in enumerate(items[:limit]):
            rowbg=ROW if i%2==0 else ALT
            row=tk.Frame(inner,bg=rowbg,padx=8,pady=4,height=self.dock_row_height)
            row.contact_id=c['id']
            if compact_width:
                row.configure(width=compact_width); row.pack(side='left',padx=(0,4))
            else: row.pack(fill='x',pady=(0,self.dock_row_gap))
            row.pack_propagate(False)
            info=tk.Frame(row,bg=rowbg,cursor='hand2')
            multi=len(c['phones'])>1; opened=c['id'] in expanded; prefix='' 
            text_width=max(75,compact_width-76) if compact_width else (480 if wide else 230)
            top=tk.Label(info,text=self.dock_fit(prefix+(c.get('quick_name') or c['name']),self.dock_name_font,text_width),fg=WHITE,bg=rowbg,font=self.dock_name_font,anchor='w',bd=0,pady=0,highlightthickness=0,justify='left',cursor='hand2')
            if multi: top.configure(image=self.dock_arrows[opened],compound='left',text=' '+self.dock_fit(c.get('quick_name') or c['name'],self.dock_name_font,text_width-25))
            if wide: top.pack(side='left',fill='y',padx=(0,16))
            else: top.pack(fill='x')
            sub=tk.Label(info,text=self.dock_fit((f'{len(c["phones"])} numbers • expand' if multi else aligned_phone(c['phones'][0]) if c['phones'] else 'No phone number'),self.dock_phone_font,text_width),fg=MUTED,bg=rowbg,font=self.dock_phone_font,anchor='w',bd=0,pady=0,highlightthickness=0,justify='left',cursor='hand2')
            if wide: sub.pack(side='left',fill='both',expand=True)
            else: sub.pack(fill='x',pady=(1,0))
            for widget in (row,info,top,sub):
                widget.bind('<Button-3>',lambda e,c=c:self.speed_context(e,c,parent))
                if widget is not row or compact_width: widget.bind('<Button-1>',lambda e,c=c:toggle(c) if len(c['phones'])>1 else self.call(c,parent))
            member=bool(fav.intersection(c.get('member_ids',(c['id'],))))
            action=self.dock_action_button(row,rowbg,c,member); action.pack(side='right',padx=(4,0))
            info.pack(side='left',fill='both',expand=True)
            self.bind_dock_row_hover(row,info,top,sub,action,rowbg,member)
            if multi and opened and not compact_width:
                for line in c['lines']:
                    number=line['number']; label=' / '.join(line['labels']) or 'Phone'
                    b=self.flat_button(inner,'    '+label+'  •  '+format_phone(number),lambda c=c,n=number:self.call(dict(c,phones=[n]),parent),bg=rowbg,hover=ROW_HOVER,size=11,anchor='w',padx=7,pady=5)
                    b.pack(fill='x',pady=(0,2))
                    b.bind('<Button-3>',lambda e,c=c,n=number:self.speed_context(e,dict(c,phones=[n]),parent,True))
        if not items:
            tk.Label(inner,text='No matching contacts' if q else 'Add favorites from your contacts' if parent==self.root else 'Search contacts to add Speed Dial',bg=background,fg=MUTED,font=(FONT,10,'bold')).pack(pady=14)
        if len(items)>limit:
            tk.Label(inner,text='Refine your search to see more results',bg=background,fg=MUTED,font=(FONT,10,'bold')).pack(pady=5)


    def toggle_dock_contact(self,c):
        cid=c['id']; pos=self.canvas.yview()[0]
        if cid in self.expanded_dock_contacts: self.expanded_dock_contacts.remove(cid)
        else: self.expanded_dock_contacts.add(cid)
        self.render_dock(); self.canvas.update_idletasks(); self.canvas.yview_moveto(pos)

    def layout_dock(self):
        # Never run update_idletasks inside a geometry transition: it can
        # re-enter focus/map handlers before the collapse has completed.
        self.dock_layout_generation+=1
        generation=self.dock_layout_generation
        for job in self.dock_layout_jobs:
            self.root.after_cancel(job)
        self.dock_layout_jobs=[]
        if self.closing:return
        if self.expanded: self.dock_panel.pack(side='top',fill='both',expand=True)
        else: self.dock_panel.pack_forget()
        self.toggle_button.configure(text='▾' if self.expanded else '▴')
        self.dock_label.configure(text=self.alias+' | Speed Dial')
        if self.dock_hidden or self.dock_suppressed:return
        def anchor():
            if self.closing or self.dock_hidden or self.dock_suppressed or generation!=self.dock_layout_generation:return
            # Use the complete primary work area, excluding the taskbar.
            # Explicit bottom anchoring prevents stale callbacks moving the bar.
            if os.name=='nt':
                from ctypes import wintypes
                rect=wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0):
                    left,top,right,bottom=rect.left,rect.top,rect.right,rect.bottom
                else: left,top=0,0; right,bottom=self.workarea()
            else: left,top=0,0; right,bottom=self.workarea()
            width=max(1,right-left); height=min(max(1,self.dock_body.winfo_reqheight()),bottom-top)
            x=left; y=max(top,bottom-height)
            self.dock.geometry(f'{width}x{height}+{x}+{y}'); self.dock.lift()
        self.dock_layout_jobs=[self.root.after_idle(anchor),self.root.after(80,anchor),self.root.after(220,anchor)]

    def toggle_dock(self):
        if self.dock_hidden or self.dock_suppressed:return
        if self.expanded: self.collapse(reset=False); return
        self.expand_dock()

    def expand_dock(self):
        if self.dock_hidden or self.dock_suppressed:return
        self.expanded=True; self.layout_dock(); self.dock.focus_force(); self.dock_entry.focus_set()

    def focus_dock_search(self,event=None):
        self.dock_entry.focus_force()
        if self.dock_query.get()==self.HINT:self.dock_query.set('')

    def dock_escape(self,event=None):
        self.collapse()
        return 'break'

    def collapse(self,reset=True):
        self.expanded=False
        if reset:
            had_open=bool(self.expanded_dock_contacts)
            self.expanded_dock_contacts.clear()
            empty='' if self.root.focus_get() is self.dock_entry else self.HINT
            if self.dock_query.get()!=empty: self.dock_query.set(empty)
            elif had_open: self.render_dock()
        self.layout_dock()

    def hide_dock(self):
        self.collapse(); self.dock_hidden=True
        # Hiding the floating window may automatically return native focus to
        # its owner. That is not an intentional reopen of Contacts Manager.
        self.dock_hide_generation+=1
        generation=self.dock_hide_generation
        self.dock_restore_armed=False; self.dock_hide_guard=True
        self.dock.withdraw()
        def release_guard():
            if self.closing or generation!=self.dock_hide_generation:return
            self.dock_hide_guard=False
        self.root.after(350,release_guard)

    def unhide_dock(self):
        if not self.dock_hidden:return
        self.dock_hidden=False; self.dock_restore_armed=False; self.dock_hide_guard=False; self.dock_hide_generation+=1
        self.update_dock_visibility()
        if not self.dock_suppressed: self.dock.deiconify(); self.layout_dock()

    def show(self):
        self.collapse(); self.main_hidden=False; self.root.deiconify(); self.root.lift(); self.root.focus_force(); self.unhide_dock()

    def close_main(self):
        if self.root.state()=='iconic': self.exit(); return
        self.collapse(); self.main_hidden=True; self.root.iconify()

    def on_unmap(self,e):
        if e.widget is not self.root or self.closing:return
        if self.root.state()=='iconic': self.main_hidden=True

    def on_map(self,e):
        if e.widget is not self.root or self.closing:return
        # Restoring the taskbar entry now restores BOTH windows. Never
        # re-minimize root after mapping: that caused the visible flash.
        self.main_hidden=False; self.unhide_dock()

    def on_focus(self,e):
        if e.widget is self.root and self.dock_hidden and self.dock_restore_armed and not self.dock_hide_guard and self.root.state() in ('normal','zoomed'): self.unhide_dock()

    def inside_app_click(self,e):
        if self.expanded and not self.modal and e.widget.winfo_toplevel()!=self.dock: self.collapse()

    def focus_out(self,e):
        self.root.after(120,self.check_focus)

    def check_focus(self):
        if not self.expanded or self.modal:return
        focus=self.root.focus_get()
        if focus is None or focus.winfo_toplevel()!=self.dock:self.collapse()

    def manager_maximized(self):
        state=self.root.state()
        if state=='zoomed': return True
        if state!='normal': return False
        try: return bool(int(self.root.attributes('-zoomed')))
        except (tk.TclError,ValueError,TypeError): return False

    def manager_foreground(self):
        if os.name=='nt':
            # The Tk client HWND may be wrapped by a native top-level HWND.
            from ctypes import wintypes
            user32=ctypes.windll.user32
            user32.GetForegroundWindow.restype=wintypes.HWND
            user32.GetAncestor.argtypes=(wintypes.HWND,wintypes.UINT)
            user32.GetAncestor.restype=wintypes.HWND
            active=user32.GetForegroundWindow()
            manager=user32.GetAncestor(self.root.winfo_id(),2)
            return bool(active and manager and active==manager)
        focus=self.root.focus_displayof()
        return focus is not None and focus.winfo_toplevel()==self.root

    def update_dock_visibility(self):
        if self.closing: return
        # Keep suppression during manager-owned confirmation dialogs as well.
        suppress=self.manager_maximized() and (self.manager_foreground() or (self.modal and self.dock_suppressed))
        if bool(suppress)==self.dock_suppressed: return
        self.dock_suppressed=bool(suppress)
        if suppress:
            self.collapse()
            self.dock.withdraw()
        elif not self.dock_hidden:
            self.dock.deiconify(); self.layout_dock()

    def outside_poll(self):
        if self.closing:return
        self.update_dock_visibility()
        if self.dock_hidden and not self.dock_hide_guard:
            if not self.manager_foreground(): self.dock_restore_armed=True
            elif self.dock_restore_armed and self.root.state() in ('normal','zoomed'): self.unhide_dock()
        if os.name=='nt' and self.expanded and not self.modal:
            down=bool((ctypes.windll.user32.GetAsyncKeyState(1)|ctypes.windll.user32.GetAsyncKeyState(2))&0x8000)
            if down and not self.last_click and self.expanded and not self.modal:
                x,y=self.root.winfo_pointerxy(); left=self.dock.winfo_rootx(); top=self.dock.winfo_rooty()
                if not(left<=x<left+self.dock.winfo_width() and top<=y<top+self.dock.winfo_height()): self.collapse()
            self.last_click=down
        else:
            self.last_click=False
        self.root.after(35 if self.expanded else 100,self.outside_poll)

    def wheel(self,e):
        if self.expanded:self.canvas.yview_scroll(-1 if getattr(e,'num',0)==4 or getattr(e,'delta',0)>0 else 1,'units')

    def exit(self):
        self.closing=True
        for job in self.root.tk.splitlist(self.root.tk.call('after','info')):
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        self.root.destroy()

    def reload_sources(self,live=None):
        try: contacts,demo,profile,old_profile,counts,warnings=load_sources(self.cfg,live)
        except Exception as exc:
            self.source_detail='Local contact read failed; previous list retained • '+str(exc)
            self.update_info(); return
        # Distinguish a missing/unreadable snapshot from a successful empty
        # mailbox. Preserve already-loaded contacts only for this same profile.
        if profile==self.profile and live is None and old_profile is None:
            previous=[c for c in self.raw_contacts if c.get('source')=='microsoft']
            if previous:
                contacts=[c for c in contacts if c.get('source') not in ('microsoft','demo')]+previous
                demo=False
                warnings.append('Local Outlook snapshot unavailable; keeping loaded contacts.')
        profile_changed=profile!=self.profile
        if profile_changed:
            self.group='All Contacts'; self.last_success=None; self.expanded_contacts.clear(); self.expanded_dock_contacts.clear(); self.expanded_sidebar_contacts.clear(); self.sidebar_signature=None
        changed=profile_changed or contacts!=self.raw_contacts or demo!=self.demo
        self.profile=profile; self.prefs.select(profile,old_profile); self.raw_contacts=contacts; self.demo=demo
        self.source_detail='; '.join(warnings)
        if changed or not self.tabs_inner.winfo_children():
            self.apply_preferences()
            if profile_changed or not self.tabs_inner.winfo_children(): self.render_tabs()
        else:
            self.update_info()

    def update_info(self):
        labels={'microsoft':'Outlook','phone':'Phone','google':'Google','demo':'Demo'}
        counts={k:sum(c.get('source')==k for c in getattr(self,'unmerged_contacts',[])) for k in labels}
        self.info.configure(text='   •   '.join([f'Total: {len(self.contacts):,} people' if len(self.contacts)!=len(getattr(self,'unmerged_contacts',self.contacts)) else f'Total: {len(self.contacts):,}',*[f'{labels[k]}: {v:,}' for k,v in counts.items() if v]]))
        last=last_sync(self.cfg)
        if last is not None: self.last_success=last
        stamp=self.last_success.strftime('%b %d, %Y  %I:%M %p').replace('  0','  ') if self.last_success else 'Not yet synced'
        details=[d for d in (self.config_error,self.cfg.get('_configuration_notice',''),self.sync_detail,self.source_detail) if d]
        if counts['microsoft'] and (self.config_error or self.sync_detail.startswith('Sync failed')):
            details.insert(0,'Offline • cached Outlook contacts')
        if self.demo: details.append('Demo')
        self.status.set('Last Sync: '+stamp+('  •  '+'  •  '.join(details) if details else ''))

    def read_settings(self):
        # Re-read on refresh, but never change accounts during an in-flight sync.
        if self.busy: return
        cfg,error=runtime_config()
        if error and not cfg and self.cfg:
            cfg=self.cfg  # current verified local identity only; sync stays blocked
        old=self.cfg
        self.cfg,self.config_error=cfg,error
        if any(old.get(k)!=cfg.get(k) for k in ('tenant_id','client_id','expected_email','user_alias')):
            self.graph=None
            self.sync_detail=''
        alias=cfg.get('user_alias','').strip() or 'Randall'
        if alias!=self.alias:
            self.alias=alias
            self.title.configure(text=f'{alias} | Contacts')
            self.layout_dock()

    def connect(self):
        if self.busy:return
        self.read_settings()
        self.reload_sources()
        if self.config_error:
            self.alert('Configuration error',self.config_error+'\nFix microsoft_sync.json and press Refresh.',parent=self.root); return
        if not configured(self.cfg): self.alert('Setup required','Configure configuration/microsoft_sync.json, then reopen the application.',parent=self.root); return
        self.start(True)

    def refresh(self):
        self.read_settings(); self.reload_sources(); self.start(False)

    def refresh_ms(self):
        return self.cfg.get('refresh_seconds',120)*1000

    def auto(self):
        self.refresh(); self.root.after(self.refresh_ms(),self.auto)

    def start(self,interactive):
        if self.busy or self.config_error or not configured(self.cfg):return
        self.busy=True; self.sync_detail='Syncing Outlook…'; self.update_info()
        def worker():
            try:
                if self.graph is None:
                    cfg=self.cfg; self.graph=Graph(cfg['tenant_id'],cfg['client_id'],cfg['expected_email'],cfg.get('user_alias',''))
                self.messages.put(('ok',self.graph.fetch(interactive)))
            except Exception as e:
                self.messages.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        if self.closing:return
        try:
            state,data=self.messages.get_nowait(); self.busy=False
            if state=='ok':
                self.sync_detail=''; self.reload_sources(data)
            else: self.sync_detail='Sync failed; use Connect if sign-in is required • '+data; self.update_info()
        except queue.Empty: pass
        self.root.after(150,self.poll)

    def export(self):
        path=filedialog.asksaveasfilename(parent=self.root,initialdir=str(CONTACTS_DIR),defaultextension='.csv',filetypes=[('CSV','*.csv')])
        if not path:return
        def safe(v): return "'"+v if v.lstrip().startswith(('=','+','-','@','\t','\r','\n')) else v
        try:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f); w.writerow(['Name','Company','Phones','Email']); w.writerows([[safe(c['name']),safe(c['company']),safe('; '.join(c['phones'])),safe(c['email'])] for c in self.contacts])
        except OSError as e:
            self.alert('Export',str(e),parent=self.root)
