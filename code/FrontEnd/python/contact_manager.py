import csv, ctypes, json, os, queue, threading, tkinter as tk, webbrowser
from pathlib import Path
from tkinter import ttk, messagebox, filedialog, simpledialog
from datetime import datetime
from graph_client import Graph
from teams_call import call_url
from app_paths import CONFIG_FILE, FAVORITES_DIR, CONTACTS_DIR, load_config
from contact_storage import load_demo

BG='#f4f6f5'; GREEN='#173d32'; LIGHT='#dfece5'; WHITE='#ffffff'
DATA=FAVORITES_DIR


class App:
    def __init__(self, root):
        self.root=root; self.contacts=load_demo(); self.demo=True; self.graph=None; self.busy=False; self.profile='demo'; self.expanded=False; self.messages=queue.Queue(); self.account='Demo'; self.filter_fav=False
        try: self.prefs=json.loads((DATA/'favorites.json').read_text())
        except (OSError,ValueError): self.prefs={}
        self.prefs.setdefault('demo',['1','2','3','4'])
        root.title('Randall Contacts'); root.geometry('950x590'); root.minsize(700,420); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',root.withdraw)
        style=ttk.Style(); style.configure('Treeview',rowheight=35,font=('Segoe UI',11)); style.configure('Treeview.Heading',font=('Segoe UI',10,'bold'))
        header=tk.Frame(root,bg=GREEN,padx=20,pady=15); header.pack(fill='x')
        tk.Label(header,text='RANDALL  |  Contacts',font=('Segoe UI',19,'bold'),fg=WHITE,bg=GREEN).pack(side='left')
        self.status=tk.StringVar(value='DEMO • sample contacts • no real calls')
        tk.Label(root,textvariable=self.status,bg=BG,fg=GREEN,anchor='w',padx=20,pady=8).pack(fill='x')
        tools=tk.Frame(root,bg=BG,padx=15,pady=5); tools.pack(fill='x')
        self.btn(tools,'Connect Microsoft 365',self.connect).pack(side='left',padx=3)
        self.btn(tools,'Refresh',self.refresh).pack(side='left',padx=3)
        self.btn(tools,'Export CSV',self.export).pack(side='left',padx=3)
        self.btn(tools,'Exit',root.destroy).pack(side='right',padx=3)
        searchbar=tk.Frame(root,bg=BG,padx=20,pady=10); searchbar.pack(fill='x')
        self.query=tk.StringVar(); self.query.trace_add('write',lambda *_:self.render())
        ttk.Entry(searchbar,textvariable=self.query,font=('Segoe UI',14)).pack(side='left',fill='x',expand=True,padx=(0,10))
        self.btn(searchbar,'All / Favorites',self.toggle_filter).pack(side='left')
        content=tk.Frame(root,bg=BG,padx=20); content.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(content,columns=('fav','name','company','phone'),show='headings',selectmode='browse')
        for key,label,width in [('fav','★',45),('name','Name',250),('company','Company',200),('phone','Phone',200)]: self.tree.heading(key,text=label); self.tree.column(key,width=width,stretch=key!='fav')
        self.tree.pack(side='left',fill='both',expand=True); scroll=ttk.Scrollbar(content,command=self.tree.yview); scroll.pack(side='right',fill='y'); self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<Double-1>',lambda _: self.selected_call())
        foot=tk.Frame(root,bg=BG,padx=20,pady=12); foot.pack(fill='x')
        self.btn(foot,'★  Toggle favorite',self.toggle_selected).pack(side='left'); self.btn(foot,'Call selected',self.selected_call,True).pack(side='right')
        self.count=tk.Label(foot,bg=BG,fg=GREEN); self.count.pack(side='left',padx=20)
        self.dock=tk.Toplevel(root); self.dock.withdraw(); self.dock.overrideredirect(True); self.dock.attributes('-topmost',True); self.dock.configure(bg=GREEN); self.dock.protocol('WM_DELETE_WINDOW',lambda:None)
        self.dock_body=tk.Frame(self.dock,bg=GREEN); self.dock_body.pack(fill='both',expand=True)
        self.render(); self.draw_dock(); self.dock.deiconify(); self.poll(); root.after(self.refresh_ms(),self.auto)
    def btn(self,parent,text,command,primary=False):
        return tk.Button(parent,text=text,command=command,font=('Segoe UI',11),bg=GREEN if primary else LIGHT,fg=WHITE if primary else GREEN,activebackground='#bed5c8',relief='flat',padx=12,pady=8,cursor='hand2')
    def favorites(self): return self.prefs.setdefault(self.profile,[])
    def render(self):
        if not hasattr(self,'tree'): return
        q=self.query.get().casefold().strip(); selected=self.tree.selection(); self.tree.delete(*self.tree.get_children()); count=0
        for i,c in enumerate(self.contacts):
            if self.filter_fav and c['id'] not in self.favorites(): continue
            if q and q not in ' '.join([c['name'],c['company'],c['email'],*c['phones']]).casefold(): continue
            self.tree.insert('', 'end',iid=str(i),values=('★' if c['id'] in self.favorites() else '',c['name'],c['company'],c['phones'][0] if c['phones'] else '')); count+=1
        if selected and self.tree.exists(selected[0]): self.tree.selection_set(selected[0])
        self.count.configure(text=f'{count} / {len(self.contacts)} contacts')
    def toggle_filter(self): self.filter_fav=not self.filter_fav; self.render()
    def selected(self):
        ids=self.tree.selection(); return self.contacts[int(ids[0])] if ids else None
    def selected_call(self):
        c=self.selected()
        if c: self.call(c,self.root)
    def toggle_selected(self):
        c=self.selected()
        if not c:return
        f=self.favorites(); cid=c['id']; f.remove(cid) if cid in f else f.append(cid)
        try:
            DATA.mkdir(parents=True,exist_ok=True); tmp=DATA/'favorites.tmp'; tmp.write_text(json.dumps(self.prefs)); tmp.replace(DATA/'favorites.json')
        except OSError: messagebox.showwarning('Favorites','Could not save favorites to disk.',parent=self.root)
        self.render(); self.draw_dock()
    def call(self,c,parent):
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
    def workarea(self):
        if os.name=='nt':
            from ctypes import wintypes
            rect=wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0): return rect.right,rect.bottom
        return self.root.winfo_screenwidth(),self.root.winfo_screenheight()-45
    def draw_dock(self):
        for w in self.dock_body.winfo_children(): w.destroy()
        if self.expanded:
            tk.Label(self.dock_body,text='Speed Dial',font=('Segoe UI',16,'bold'),fg=WHITE,bg=GREEN,pady=8).pack(fill='x')
            panel=tk.Frame(self.dock_body,bg=GREEN); panel.pack(fill='both',expand=True,padx=10)
            canvas=tk.Canvas(panel,bg=GREEN,highlightthickness=0,height=240); canvas.pack(side='left',fill='both',expand=True)
            scroll=ttk.Scrollbar(panel,command=canvas.yview); scroll.pack(side='right',fill='y'); canvas.configure(yscrollcommand=scroll.set)
            inner=tk.Frame(canvas,bg=GREEN); wid=canvas.create_window((0,0),window=inner,anchor='nw'); inner.bind('<Configure>',lambda _:canvas.configure(scrollregion=canvas.bbox('all'))); canvas.bind('<Configure>',lambda e:canvas.itemconfigure(wid,width=e.width))
            cs={c['id']:c for c in self.contacts}
            for cid in self.favorites():
                c=cs.get(cid)
                if c:self.btn(inner,c['name']+'   •   Call',lambda c=c:self.call(c,self.dock)).pack(fill='x',pady=3)
            if not any(cid in cs for cid in self.favorites()): tk.Label(inner,text='Add favorites in Contacts',bg=GREEN,fg=WHITE).pack(pady=10)
            self.btn(self.dock_body,'Open all contacts',self.show).pack(fill='x',padx=10,pady=6)
        self.btn(self.dock_body,('▼' if self.expanded else '▲')+'   RANDALL  |  Quick Dial',self.toggle_dock,True).pack(fill='x')
        self.dock.update_idletasks(); right,bottom=self.workarea(); width=320; height=self.dock_body.winfo_reqheight(); self.dock.geometry(f'{width}x{height}+{max(0,right-width-12)}+{max(0,bottom-height-8)}'); self.dock.lift()
    def toggle_dock(self): self.expanded=not self.expanded; self.draw_dock()
    def show(self): self.root.deiconify(); self.root.lift(); self.root.focus_force()
    def connect(self):
        if self.busy:return
        try:
            cfg=load_config()
            if not cfg.get('expected_email','').strip(): raise ValueError('Set expected_email to the mailbox sign-in address.')
            self.graph=Graph(cfg['tenant_id'],cfg['client_id'],cfg['expected_email'])
        except Exception as e: messagebox.showerror('Setup required',f'Configure configuration/microsoft_sync.json and run build/Build.bat.\n{e}',parent=self.root); return
        self.start(True)
    def refresh(self):
        if self.demo: self.status.set('Demo • sample data • connect Microsoft 365 for live contacts'); return
        self.start(False)
    def refresh_ms(self):
        try: return load_config().get('refresh_seconds',120)*1000
        except (OSError,ValueError): return 120000
    def auto(self):
        if not self.demo:self.start(False)
        self.root.after(self.refresh_ms(),self.auto)
    def start(self,interactive):
        if self.busy or not self.graph:return
        self.busy=True; self.status.set('Reading Outlook contacts…')
        graph=self.graph
        def worker():
            try:self.messages.put(('ok',graph.fetch(interactive)))
            except Exception as e:self.messages.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        try:
            state,data=self.messages.get_nowait(); self.busy=False
            if state=='ok':
                contacts,profile,account=data
                if not profile: self.status.set('Unable to identify account; contacts not loaded. Reconnect.'); self.root.after(150,self.poll); return
                self.contacts=contacts; self.profile=profile; self.account=account; self.demo=False; self.status.set(f'{account} • Read-only • {len(contacts)} contacts • {datetime.now():%H:%M:%S}'); self.render(); self.draw_dock()
            else:self.status.set('Sync failed • previous list retained • '+data)
        except queue.Empty:pass
        self.root.after(150,self.poll)
    def export(self):
        path=filedialog.asksaveasfilename(parent=self.root,initialdir=str(CONTACTS_DIR if self.demo else CONTACTS_DIR/'Microsoft'),defaultextension='.csv',filetypes=[('CSV','*.csv')]);
        if not path:return
        def safe(v):return "'"+v if v.lstrip().startswith(('=','+','-','@','\t','\r','\n')) else v
        try:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f); w.writerow(['Name','Company','Phones','Email']); w.writerows([[safe(c['name']),safe(c['company']),safe('; '.join(c['phones'])),safe(c['email'])] for c in self.contacts])
        except OSError as e: messagebox.showerror('Export',str(e),parent=self.root)

