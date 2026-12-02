"""Single-window Contacts Manager and persistent, collapsible Speed Dial."""
import csv, ctypes, os, queue, re, threading, tkinter as tk, webbrowser
from tkinter import ttk, messagebox, filedialog, simpledialog
from graph_client import Graph
from teams_call import call_url
from app_paths import CONTACTS_DIR, load_config
from contact_sources import configured, load_sources, last_sync
from contact_preferences import Preferences
from icon_data import ICON_PNG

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


def matches(c, text):
    q=text.strip().casefold()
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
        self.root=root; self.contacts=[]; self.raw_contacts=[]; self.demo=True; self.graph=None; self.busy=False; self.profile='demo'; self.messages=queue.Queue(); self.expanded=False; self.dock_hidden=False; self.restore_dock_only=False; self.main_hidden=False; self.modal=0; self.group='All Contacts'; self.sync_detail=''; self.toast_job=None; self.last_click=False; self.closing=False; self.hover_action_row=None
        self.prefs=Preferences(); self.prefs.select('demo')
        try: self.cfg=load_config()
        except (OSError,ValueError,TypeError): self.cfg={}
        self.alias=self.cfg.get('user_alias','').strip() or 'Randall'

        root.title('Contacts Manager'); root.geometry('1080x690'); root.minsize(860,520); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',self.close_main)
        self.icon=tk.PhotoImage(data=ICON_PNG); root.iconphoto(True,self.icon)
        self.style=ttk.Style(root); self.style.theme_use('clam'); self.images=[]; self.setup_style()

        header=tk.Frame(root,bg=GREEN,padx=22,pady=14); header.pack(fill='x')
        self.title=tk.Label(header,text=f'{self.alias} | Contacts',font=(FONT,20,'bold'),fg=WHITE,bg=GREEN,anchor='w',justify='left')
        self.title.pack(side='left',fill='x',expand=True)
        header.bind('<Configure>',lambda e:self.title.configure(wraplength=max(220,e.width-220)))
        self.more=tk.Menubutton(header,text='More Options ▾',font=(FONT,10,'bold'),bg=GREEN,fg=WHITE,activebackground=ACCENT,activeforeground=WHITE,relief='flat',cursor='hand2',bd=0,highlightthickness=0)
        self.more.pack(side='right')
        m=self.menu(self.more); self.more.configure(menu=m)
        for label,cmd in [('Connect Microsoft 365',self.connect),('Export CSV',self.export),('Restore removed contacts',self.restore_removed)]:
            m.add_command(label=label,command=cmd)
        m.add_separator(); m.add_command(label='Exit Program',foreground=RED,command=self.exit)

        searchbar=tk.Frame(root,bg=BG,padx=22); searchbar.pack(fill='x',pady=(12,8))
        self.query=tk.StringVar(); self.query.trace_add('write',lambda *_:self.render())
        self.entry=ttk.Entry(searchbar,textvariable=self.query,font=(FONT,13,'bold'),style='Rounded.TEntry')
        self.entry.pack(side='left',fill='x',expand=True,padx=(0,10))
        self.placeholder(self.entry,self.query)
        self.refresh_button=self.icon_button(searchbar,self.REFRESH,self.refresh,bg=PANEL,hover='#29352f',size=15,width=3)
        self.refresh_button.pack(side='right')

        self.info=tk.Label(root,bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w',padx=23); self.info.pack(fill='x',pady=(0,4))
        self.status=tk.StringVar(); tk.Label(root,textvariable=self.status,bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w',padx=23).pack(fill='x',pady=(0,10))

        tabs=tk.Frame(root,bg=BG,padx=22); tabs.pack(fill='x',pady=(0,10))
        self.tabs_canvas=tk.Canvas(tabs,bg=BG,height=40,highlightthickness=0); self.tabs_canvas.pack(fill='x',expand=True)
        self.tabs_scroll=ttk.Scrollbar(tabs,orient='horizontal',command=self.tabs_canvas.xview)
        self.tabs_canvas.configure(xscrollcommand=self.tabs_scroll.set)
        self.tabs_inner=tk.Frame(self.tabs_canvas,bg=BG)
        self.tabs_id=self.tabs_canvas.create_window((0,0),window=self.tabs_inner,anchor='nw')
        self.tabs_inner.bind('<Configure>',lambda e:self.tab_scroll())
        self.tabs_canvas.bind('<Configure>',lambda e:self.tab_scroll())

        content=tk.Frame(root,bg=BG,padx=22); content.pack(fill='both',expand=True,pady=(0,12))
        self.tree=ttk.Treeview(content,columns=('name','company','phone','action'),show='headings',selectmode='browse',style='Contacts.Treeview')
        for key,label,width in [('name','Name',340),('company','Company',270),('phone','Phone',250),('action','',86)]:
            self.tree.heading(key,text=label)
            self.tree.column(key,width=width,minwidth=80 if key!='action' else 70,stretch=key!='action',anchor='center' if key=='action' else 'w')
        self.tree.tag_configure('even',background=ROW,foreground=WHITE)
        self.tree.tag_configure('odd',background=ALT,foreground=WHITE)
        self.tree.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(content,command=self.tree.yview); scroll.pack(side='right',fill='y'); self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<ButtonRelease-1>',self.tree_click); self.tree.bind('<Double-1>',self.tree_double); self.tree.bind('<Button-3>',self.context); self.tree.bind('<Return>',lambda e:self.selected_call())
        self.tree.bind('<Motion>',self.tree_motion,add='+'); self.tree.bind('<Leave>',self.tree_leave,add='+')
        root.bind('<Configure>',self.resize_columns,add='+')

        foot=tk.Frame(root,bg=BG,padx=22); foot.pack(fill='x',pady=(0,12))
        self.call_button=self.btn(foot,'Call Selected',self.selected_call,True); self.call_button.pack(side='left')
        self.notice=tk.Label(foot,text='',bg=BG,fg=MUTED,font=(FONT,10,'bold'),anchor='w'); self.notice.pack(side='left',fill='x',expand=True,padx=(14,0))

        self.dock=tk.Toplevel(root); self.dock.withdraw(); self.dock.overrideredirect(True); self.dock.attributes('-topmost',True); self.dock.configure(bg=GREEN)
        self.dock_body=tk.Frame(self.dock,bg=GREEN,padx=0,pady=0); self.dock_body.pack(fill='both',expand=True)
        self.dock_header=tk.Frame(self.dock_body,bg=GREEN); self.dock_header.pack(side='bottom',fill='x')
        self.toggle_button=self.flat_button(self.dock_header,'',self.toggle_dock,bg=GREEN,hover=ACCENT,size=11,padx=14,pady=10,anchor='w')
        self.toggle_button.pack(side='left',fill='x',expand=True)
        self.hide_button=self.flat_button(self.dock_header,self.MINUS,self.hide_dock,bg=GREEN,hover=ACCENT,size=13,width=2,padx=6,pady=3)
        self.hide_button.pack(side='right',padx=(0,2),pady=(2,0),anchor='ne')

        self.dock_panel=tk.Frame(self.dock_body,bg=GREEN,padx=9,pady=9)
        self.dock_title_button=self.flat_button(self.dock_panel,'Speed Dial  ▾',self.collapse,bg=GREEN,hover=ACCENT,size=12,padx=0,pady=4,anchor='w')
        self.dock_title_button.pack(fill='x',pady=(0,6))
        self.dock_query=tk.StringVar(); self.dock_query.trace_add('write',lambda *_:self.render_dock())
        self.dock_entry=ttk.Entry(self.dock_panel,textvariable=self.dock_query,font=(FONT,11,'bold'),style='Rounded.TEntry')
        self.dock_entry.pack(fill='x',pady=(0,8)); self.placeholder(self.dock_entry,self.dock_query)
        panel=tk.Frame(self.dock_panel,bg=GREEN); panel.pack(fill='both',expand=True)
        self.canvas=tk.Canvas(panel,bg=GREEN,highlightthickness=0,height=255,width=330); self.canvas.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(panel,command=self.canvas.yview); scroll.pack(side='right',fill='y'); self.canvas.configure(yscrollcommand=scroll.set)
        self.inner=tk.Frame(self.canvas,bg=GREEN)
        self.inner_id=self.canvas.create_window((0,0),window=self.inner,anchor='nw')
        self.inner.bind('<Configure>',lambda _:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(self.inner_id,width=e.width))
        self.dock_notice=tk.Label(self.dock_panel,bg=GREEN,fg=WHITE,font=(FONT,9,'bold'),anchor='w'); self.dock_notice.pack(fill='x',pady=(5,3))
        self.open_button=self.flat_button(self.dock_panel,'Open Contacts Manager',self.show,bg=GREEN,hover=ACCENT,size=11,padx=0,pady=6)
        self.open_button.pack(fill='x',pady=(2,0))

        self.dock.bind('<Escape>',lambda e:self.collapse()); self.dock.bind('<FocusOut>',self.focus_out,add='+'); self.dock.bind('<MouseWheel>',self.wheel,add='+'); self.dock.bind('<Button-4>',self.wheel,add='+'); self.dock.bind('<Button-5>',self.wheel,add='+')
        root.bind('<Map>',self.on_map,add='+'); root.bind('<Unmap>',self.on_unmap,add='+'); root.bind('<FocusIn>',self.on_focus,add='+'); root.bind_all('<Button-1>',self.inside_app_click,add='+')

        self.reload_sources(); self.dock.deiconify(); self.layout_dock(); self.poll(); root.after(100,self.outside_poll); root.after(50,lambda:self.start(False)); root.after(self.refresh_ms(),self.auto)

    def placeholder(self,entry,var):
        var.set(self.HINT)
        def enter(_):
            if var.get()==self.HINT: var.set('')
        def leave(_):
            if not var.get(): var.set(self.HINT)
        entry.bind('<FocusIn>',enter,add='+'); entry.bind('<FocusOut>',leave,add='+')

    def search_text(self,var):
        return '' if var.get()==self.HINT else var.get()

    def rounded(self,color,outline=None):
        img=tk.PhotoImage(width=25,height=25); img.put(BG,to=(0,0,25,25))
        for y in range(25):
            for x in range(25):
                dx=max(0,6-x,x-18); dy=max(0,6-y,y-18)
                if dx*dx+dy*dy<=36:
                    img.put(outline if outline and dx*dx+dy*dy>=25 else color,(x,y))
        self.images.append(img); return img

    def setup_style(self):
        s=self.style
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
        s.configure('Contacts.Treeview',background=BG,fieldbackground=BG,foreground=WHITE,rowheight=39,font=(FONT,11,'bold'),borderwidth=0,bordercolor=BG,lightcolor=BG,darkcolor=BG)
        s.configure('Contacts.Treeview.Heading',background=GREEN,foreground=WHITE,font=(FONT,10,'bold'),relief='flat')
        s.map('Contacts.Treeview',background=[('selected',ACCENT)],foreground=[('selected',WHITE)])
        s.map('Contacts.Treeview.Heading',background=[('active',ACCENT)])
        s.configure('TScrollbar',background='#3d5248',troughcolor=BG,arrowcolor=WHITE,bordercolor=BG,lightcolor=BG,darkcolor=BG)

    def btn(self,parent,text,command,primary=False):
        return ttk.Button(parent,text=text,command=command,style='Primary.TButton' if primary else 'Rounded.TButton',cursor='hand2')

    def flat_button(self,parent,text,command,bg=None,hover=None,size=11,width=None,padx=8,pady=4,anchor='center',fg=WHITE):
        bg=bg or PANEL; hover=hover or ACCENT
        b=tk.Button(parent,text=text,command=command,bg=bg,fg=fg,activebackground=hover,activeforeground=WHITE,relief='flat',bd=0,highlightthickness=0,font=(FONT,size,'bold'),cursor='hand2',padx=padx,pady=pady,anchor=anchor,compound='center')
        if width is not None:
            b.configure(width=width)
        b.bind('<Enter>',lambda _ : b.configure(bg=hover))
        b.bind('<Leave>',lambda _ : b.configure(bg=bg))
        return b

    def icon_button(self,parent,text,command,bg=None,hover=None,size=13,width=2):
        return self.flat_button(parent,text,command,bg=bg or PANEL,hover=hover or ACCENT,size=size,width=width,padx=6,pady=6)

    def menu(self,parent):
        return tk.Menu(parent,tearoff=False,bg=PANEL,fg=WHITE,activebackground=ACCENT,activeforeground=WHITE,font=(FONT,11,'bold'),borderwidth=1)

    def favorites(self):
        return self.prefs.groups['Favorites']

    def tab_scroll(self):
        self.tabs_canvas.configure(scrollregion=self.tabs_canvas.bbox('all'))
        if self.tabs_inner.winfo_reqwidth()>self.tabs_canvas.winfo_width(): self.tabs_scroll.pack(fill='x')
        else: self.tabs_scroll.pack_forget()

    def render_tabs(self):
        for w in self.tabs_inner.winfo_children(): w.destroy()
        for group in ['All Contacts',*self.prefs.groups]:
            self.btn(self.tabs_inner,group,lambda g=group:self.select_group(g),group==self.group).pack(side='left',padx=(0,6))
        self.btn(self.tabs_inner,self.PLUS,self.new_group).pack(side='left')
        self.tab_scroll()

    def select_group(self,group):
        self.group=group; self.hover_action_row=None; self.render_tabs(); self.render()

    def new_group(self):
        name=simpledialog.askstring('New group','Group name:',parent=self.root)
        if name is None or not name.strip(): return
        if self.safe(lambda:self.prefs.add_group(name)) is True: self.select_group(name.strip())
        else: self.toast('Duplicate Found')

    def safe(self,fn):
        try: return fn()
        except (OSError,ValueError,KeyError) as e:
            messagebox.showerror('Contacts Manager',str(e),parent=self.root); return None

    def toast(self,text):
        if self.toast_job: self.root.after_cancel(self.toast_job)
        self.notice.configure(text=text); self.dock_notice.configure(text=text)
        self.toast_job=self.root.after(3000,self.clear_toast)

    def clear_toast(self):
        self.notice.configure(text=''); self.dock_notice.configure(text=''); self.toast_job=None

    def is_in_group(self, group, cid):
        return cid in self.prefs.groups.get(group, [])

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
            if ids is not None and c['id'] not in ids: continue
            if not matches(c,q): continue
            visible.append(c)
        return visible

    def render(self):
        if not hasattr(self,'tree'): return
        old=self.tree.selection(); view=self.tree.yview(); self.tree.delete(*self.tree.get_children())
        for n,c in enumerate(self.visible_contacts()):
            action=self.current_action_text(c['id'], hovered=(c['id']==self.hover_action_row))
            self.tree.insert('','end',iid=c['id'],values=(self.name_prefix(c['id'])+c['name'],c['company'],format_phone(c['phones'][0]) if c['phones'] else '', action),tags=('even' if n%2==0 else 'odd',))
        if old and self.tree.exists(old[0]): self.tree.selection_set(old[0])
        if view: self.tree.yview_moveto(view[0])
        self.resize_columns()

    def tree_motion(self,e):
        row = self.tree.identify_row(e.y) if self.tree.identify_column(e.x) == '#4' and self.tree.identify_region(e.x,e.y) == 'cell' else None
        if row != self.hover_action_row:
            self.hover_action_row = row
            self.render()

    def tree_leave(self,_):
        if self.hover_action_row is not None:
            self.hover_action_row=None
            self.render()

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
        ids=self.tree.selection(); return next((c for c in self.contacts if ids and c['id']==ids[0]),None)

    def tree_click(self,e):
        if self.tree.identify_column(e.x)=='#4' and self.tree.identify_region(e.x,e.y)=='cell':
            cid=self.tree.identify_row(e.y); c=next((c for c in self.contacts if c['id']==cid),None)
            if c: self.perform_row_action(c)

    def tree_double(self,e):
        if self.tree.identify_region(e.x,e.y)=='cell' and self.tree.identify_column(e.x)!='#4': self.selected_call()

    def selected_call(self):
        c=self.selected()
        if c: self.call(c,self.root)

    def add_group(self,group,c):
        def identity(x):
            phones={re.sub(r'\D','',p)[-10:] for p in x['phones'] if len(re.sub(r'\D','',p))>=7}
            emails={v.strip().casefold() for v in x['email'].split(',') if v.strip()}
            return x['name'].strip().casefold(),phones,emails
        name,phones,emails=identity(c)
        for other in self.contacts:
            if other['id'] not in self.prefs.groups[group]: continue
            on,op,oe=identity(other)
            if other['id']==c['id'] or (on==name and (phones & op or emails & oe)):
                self.toast('Duplicate Found'); return
        result=self.safe(lambda:self.prefs.add(group,c['id']))
        if result is False: self.toast('Duplicate Found')
        elif result is True: self.render(); self.render_dock(); self.toast(f'Added to {group}')

    def remove_group(self,group,c):
        if messagebox.askyesno('Remove from group',f'Are you sure you want to remove "{c["name"]}" from "{group}"?',parent=self.root):
            self.safe(lambda:self.prefs.remove(group,c['id'])); self.render(); self.render_dock(); self.toast(f'Removed from {group}')

    def context(self,e):
        cid=self.tree.identify_row(e.y)
        if not cid:return
        self.tree.selection_set(cid); c=self.selected(); m=self.menu(self.root)
        m.add_command(label=f'{self.STAR}  Favorite',command=lambda:self.add_group('Favorites',c)); groups=self.menu(m)
        for g in self.prefs.groups: groups.add_command(label=g,command=lambda g=g:self.add_group(g,c))
        m.add_cascade(label=f'{self.PERSON}  Group',menu=groups); m.add_command(label='✎  Edit Contact',command=lambda:self.edit(c)); removes=self.menu(m)
        memberships=[g for g,ids in self.prefs.groups.items() if cid in ids]
        for g in memberships: removes.add_command(label=g,command=lambda g=g:self.remove_group(g,c))
        m.add_cascade(label=f'{self.MINUS}  Remove',menu=removes,state='normal' if memberships else 'disabled'); m.add_separator(); m.add_command(label='Delete User',foreground=RED,command=lambda:self.delete(c))
        try: m.tk_popup(e.x_root,e.y_root)
        finally: m.grab_release()

    def edit(self,c):
        w=tk.Toplevel(self.root); w.title('Edit Contact'); w.configure(bg=BG); w.transient(self.root); w.grab_set(); entries={}
        tk.Label(w,text='Local contact edits (source is unchanged)',bg=BG,fg=MUTED,font=(FONT,10,'bold')).pack(padx=18,pady=10)
        for key,label,value in [('name','Name',c['name']),('company','Company',c['company']),('phones','Phone numbers (separate with semicolons)','; '.join(c['phones'])),('email','Email',c['email'])]:
            tk.Label(w,text=label,bg=BG,fg=WHITE,font=(FONT,10,'bold'),anchor='w').pack(fill='x',padx=18)
            var=tk.StringVar(value=value); entries[key]=var; ttk.Entry(w,textvariable=var,style='Rounded.TEntry',width=44).pack(fill='x',padx=18,pady=(2,9))
        def save():
            values={k:v.get().strip() for k,v in entries.items()}; values['phones']=[p.strip() for p in values['phones'].split(';') if p.strip()]
            values['quick_name']=values['name']
            if not values['name']: messagebox.showwarning('Edit Contact','A name is required.',parent=w); return
            if self.safe(lambda:(self.prefs.edit(c['id'],values),True)[1]): w.destroy(); self.apply_preferences(); self.toast('Contact updated locally')
        self.btn(w,'Save Changes',save,True).pack(pady=10)

    def delete(self,c):
        if messagebox.askyesno('Delete User',f'Are you sure you want to permanently remove "{c["name"]}" from Contacts Manager?\n\nThis removes the contact from this manager and all groups. The original Outlook or imported contact is not deleted.',icon='warning',parent=self.root):
            if self.safe(lambda:(self.prefs.exclude(c['id']),True)[1]): self.apply_preferences(); self.toast('Contact removed from manager')

    def restore_removed(self):
        if messagebox.askyesno('Restore contacts','Restore all locally removed contacts for this profile? Groups are not restored.',parent=self.root): self.safe(self.prefs.restore); self.apply_preferences()

    def apply_preferences(self):
        self.contacts=self.prefs.apply(self.raw_contacts); self.contacts.sort(key=lambda c:c['name'].casefold()); self.update_info(); self.render(); self.render_dock()

    def call(self,c,parent):
        self.modal+=1
        try:
            phones=c['phones']
            if not phones: messagebox.showinfo('Call','No number on this contact.',parent=parent); return
            number=phones[0]
            if len(phones)>1:
                number=simpledialog.askstring('Choose number','Enter one of these numbers:\n'+'\n'.join(phones),initialvalue=number,parent=parent)
                if number not in phones:return
            if self.demo: messagebox.showinfo('Demo',f'Would open Teams for {c["name"]}\n{number}\nNo actual call placed.',parent=parent); return
            try: url=call_url(number)
            except ValueError as e: messagebox.showwarning('Call',str(e),parent=parent); return
            if not webbrowser.open(url): messagebox.showwarning('Call','Could not open the Teams link.',parent=parent)
        finally:
            self.modal-=1

    def workarea(self):
        if os.name=='nt':
            from ctypes import wintypes
            rect=wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0): return rect.right,rect.bottom
        return self.root.winfo_screenwidth(),self.root.winfo_screenheight()-45

    def dock_action_button(self,parent,rowbg,c,fav):
        if fav:
            btn=self.flat_button(parent,self.STAR,lambda c=c:self.remove_group('Favorites',c),bg=rowbg,hover=rowbg,size=14,width=2,padx=4,pady=3)
            btn.bind('<Enter>',lambda _ , b=btn: b.configure(text=self.MINUS,bg=rowbg,fg=RED))
            btn.bind('<Leave>',lambda _ , b=btn: b.configure(text=self.STAR,bg=rowbg,fg=WHITE))
            return btn
        return self.flat_button(parent,self.PLUS,lambda c=c:self.add_group('Favorites',c),bg=rowbg,hover=rowbg,size=14,width=2,padx=4,pady=3)

    def render_dock(self):
        if not hasattr(self,'inner'): return
        for w in self.inner.winfo_children(): w.destroy()
        q=self.search_text(self.dock_query).strip(); fav=set(self.favorites()); cs={c['id']:c for c in self.contacts}
        items=[c for c in self.contacts if matches(c,q)] if q else [cs[i] for i in self.favorites() if i in cs]
        for i,c in enumerate(items[:150]):
            rowbg=ROW if i%2==0 else ALT
            row=tk.Frame(self.inner,bg=rowbg,padx=8,pady=6); row.pack(fill='x',pady=2)
            info=tk.Frame(row,bg=rowbg,cursor='hand2'); info.pack(side='left',fill='both',expand=True)
            top=tk.Label(info,text=c.get('quick_name') or c['name'],fg=WHITE,bg=rowbg,font=(FONT,11,'bold'),anchor='w',wraplength=230,justify='left',cursor='hand2')
            top.pack(fill='x')
            sub=tk.Label(info,text=format_phone(c['phones'][0]) if c['phones'] else 'No phone number',fg=MUTED,bg=rowbg,font=(FONT,9,'bold'),anchor='w',wraplength=230,justify='left',cursor='hand2')
            sub.pack(fill='x',pady=(1,0))
            for widget in (info,top,sub): widget.bind('<Button-1>',lambda e,c=c:self.call(c,self.dock))
            self.dock_action_button(row,rowbg,c,c['id'] in fav).pack(side='right',padx=(8,0))
        if not items:
            tk.Label(self.inner,text='No matching contacts' if q else 'Search contacts to add Speed Dial',bg=GREEN,fg=MUTED,font=(FONT,10,'bold')).pack(pady=14)
        if len(items)>150:
            tk.Label(self.inner,text='Refine your search to see more results',bg=GREEN,fg=MUTED,font=(FONT,10,'bold')).pack(pady=5)
        self.canvas.yview_moveto(0)

    def layout_dock(self):
        if self.dock_hidden:return
        if self.expanded: self.dock_panel.pack(side='top',fill='both',expand=True)
        else: self.dock_panel.pack_forget()
        arrow='▼' if self.expanded else '▶'
        label=self.alias+' | Speed Dial'
        self.toggle_button.configure(text=f'{arrow}   {label}')
        self.dock_title_button.configure(text='Speed Dial  ▾')
        self.dock.update_idletasks(); right,bottom=self.workarea(); width=370; height=self.dock_body.winfo_reqheight(); self.dock.geometry(f'{width}x{height}+{max(0,right-width-12)}+{max(0,bottom-height-8)}'); self.dock.lift()

    def toggle_dock(self):
        if self.expanded: self.collapse(); return
        self.expanded=True; self.layout_dock(); self.dock.focus_force(); self.dock_entry.focus_set()

    def collapse(self):
        if not self.expanded:return
        self.expanded=False; self.dock_query.set(self.HINT); self.layout_dock()

    def hide_dock(self):
        self.collapse(); self.dock_hidden=True; self.restore_dock_only=self.main_hidden or self.root.state()=='iconic'; self.dock.withdraw()

    def unhide_dock(self):
        if not self.dock_hidden:return
        self.dock_hidden=False; self.dock.deiconify(); self.layout_dock()

    def show(self):
        self.collapse(); self.restore_dock_only=False; self.main_hidden=False; self.root.deiconify(); self.root.lift(); self.root.focus_force()

    def close_main(self):
        if self.root.state()=='iconic': self.exit(); return
        self.collapse(); self.main_hidden=True; self.root.iconify()

    def on_unmap(self,e):
        if e.widget is not self.root or self.closing:return
        if self.root.state()=='iconic':
            self.main_hidden=True
            if self.dock_hidden and not self.restore_dock_only:self.unhide_dock()

    def on_map(self,e):
        if e.widget is not self.root or self.closing:return
        if self.dock_hidden and self.restore_dock_only:
            self.restore_dock_only=False; self.unhide_dock(); self.root.after_idle(self.reminimize)
        else:
            self.main_hidden=False; self.unhide_dock()

    def reminimize(self):
        if self.closing:return
        self.main_hidden=True; self.root.iconify(); self.dock.lift()

    def on_focus(self,e):
        if self.dock_hidden and not self.restore_dock_only and self.root.state()=='normal': self.unhide_dock()

    def inside_app_click(self,e):
        if self.expanded and not self.modal and e.widget.winfo_toplevel()!=self.dock: self.collapse()

    def focus_out(self,e):
        self.root.after(120,self.check_focus)

    def check_focus(self):
        if not self.expanded or self.modal:return
        focus=self.root.focus_get()
        if focus is None or focus.winfo_toplevel()!=self.dock:self.collapse()

    def outside_poll(self):
        if self.closing:return
        if os.name=='nt':
            down=bool((ctypes.windll.user32.GetAsyncKeyState(1)|ctypes.windll.user32.GetAsyncKeyState(2))&0x8000)
            if down and not self.last_click and self.expanded and not self.modal:
                x,y=self.root.winfo_pointerxy(); left=self.dock.winfo_rootx(); top=self.dock.winfo_rooty()
                if not(left<=x<left+self.dock.winfo_width() and top<=y<top+self.dock.winfo_height()): self.collapse()
            self.last_click=down
        self.root.after(35,self.outside_poll)

    def wheel(self,e):
        if self.expanded:self.canvas.yview_scroll(-1 if getattr(e,'num',0)==4 or getattr(e,'delta',0)>0 else 1,'units')

    def resize_columns(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        try:
            total=max(760,self.tree.winfo_width()-6)
        except tk.TclError:
            return
        action=84
        remaining=max(500,total-action)
        name=max(250,int(remaining*0.40)); company=max(180,int(remaining*0.31)); phone=max(170,remaining-name-company)
        self.tree.column('name',width=name); self.tree.column('company',width=company); self.tree.column('phone',width=phone); self.tree.column('action',width=action)

    def exit(self):
        self.closing=True
        for job in self.root.tk.splitlist(self.root.tk.call('after','info')):
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        self.root.destroy()

    def reload_sources(self,live=None):
        try: contacts,demo,profile,old_profile,counts,warnings=load_sources(self.cfg,live)
        except Exception as exc: self.status.set('Local contact read failed • previous list retained • '+str(exc)); return
        if profile!=self.profile:self.group='All Contacts'
        self.profile=profile; self.prefs.select(profile,old_profile); self.raw_contacts=contacts; self.demo=demo
        self.sync_detail='; '.join(warnings); self.apply_preferences(); self.render_tabs()

    def update_info(self):
        labels={'microsoft':'Outlook','phone':'Phone','google':'Google','demo':'Demo'}
        counts={k:sum(c.get('source')==k for c in self.contacts) for k in labels}
        self.info.configure(text='   •   '.join([f'Total: {len(self.contacts):,}',*[f'{labels[k]}: {v:,}' for k,v in counts.items() if v]]))
        last=last_sync(self.cfg)
        stamp=last.strftime('%b %d, %Y  %I:%M %p').replace('  0','  ') if last else 'Not yet synced'
        self.status.set('Last Sync: '+stamp+('  •  '+self.sync_detail if self.sync_detail else '')+('  •  Demo' if self.demo else ''))

    def connect(self):
        if self.busy:return
        if not configured(self.cfg): messagebox.showerror('Setup required','Configure configuration/microsoft_sync.json, then reopen the application.',parent=self.root); return
        self.start(True)

    def refresh(self):
        self.reload_sources(); self.start(False)

    def refresh_ms(self):
        return self.cfg.get('refresh_seconds',120)*1000

    def auto(self):
        self.refresh(); self.root.after(self.refresh_ms(),self.auto)

    def start(self,interactive):
        if self.busy or not configured(self.cfg):return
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
            if state=='ok': self.reload_sources(data)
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
            messagebox.showerror('Export',str(e),parent=self.root)
