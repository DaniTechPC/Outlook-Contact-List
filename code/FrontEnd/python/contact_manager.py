"""Single-window Contacts Manager and persistent, collapsible Speed Dial."""
# v0.4.19: non-input clicks explicitly transfer focus to the main search entry.
import csv, ctypes, os, queue, re, threading, tkinter as tk, unicodedata
from datetime import datetime
from tkinter import ttk, filedialog, font as tkfont
from functools import lru_cache
from graph_client import Graph
from teams_call import call_url, launch_call
from app_paths import CONTACTS_DIR, runtime_config
from contact_sources import configured, load_sources, last_sync
from contact_preferences import Preferences
from contact_grouping import merge_contacts, name_parts
from icon_data import ICON_PNG

# Light palette. Legacy names GREEN and WHITE are retained for existing widgets.
ROW_HOVER='#eee8fb'; ALT_HOVER='#e7dff8'
BG='#ffffff'; PANEL='#f1f2f5'; ROW='#ffffff'; ALT='#f6f6f9'; GREEN='#ece6fa'; ACCENT='#ddd0f7'; WHITE='#292435'; MUTED='#645e70'; RED='#b42339'; FONT='Segoe UI'
PURPLE='#7041c4'; PURPLE_HOVER='#5930a4'; ON_PURPLE='#ffffff'
PHONE_ICON='☎'


@lru_cache(maxsize=16384)
def name_sort_key(value):
    name=str(value or '').strip()
    folded=''.join(ch for ch in unicodedata.normalize('NFKD',name.casefold()) if not unicodedata.combining(ch))
    placeholder=re.sub(r'[\W_]+',' ',folded).strip()
    placeholder=re.sub(r'\s+\d+$','',placeholder)
    if not name or placeholder in {'unnamed','unnamed contact','unknown','unknown contact','no name','no name contact','name unknown','not named','contact unnamed','contact unknown','none','n a','null','no contact name','no name provided','unnamed person','unknown name','untitled contact','untitled','unknown person','no display name','not available','not specified'}:
        return (2,folded)
    return (0 if name[0].isalpha() else 1,folded)


@lru_cache(maxsize=16384)
def personal_sort_parts(display, personal, first, last):
    """Use given name first, then family name, independent of display format."""
    if first or last:
        # Strip recognized line suffixes and bracketed annotations from the
        # structured name without letting a middle name outrank the surname.
        combined=' '.join(filter(None,(first,last)))
        base,_=name_parts(combined)
        if base!=combined and first and base.startswith(first+' '):
            last=base[len(first):].strip()
        clean=lambda v: re.sub(r'\([^()]*\)|\[[^\[\]]*\]', ' ',v).strip()
        given,family=clean(first),clean(last)
    else:
        base=name_parts(personal or display)[0]
        base=re.sub(r'\([^()]*\)|\[[^\[\]]*\]', ' ',base).strip()
        if ',' in base:
            family,given=(part.strip() for part in base.split(',',1))
        else:
            parts=base.split(maxsplit=1)
            given=parts[0] if parts else ''
            family=parts[1] if len(parts)>1 else ''
    if not given:
        given,family=family,''
    return (name_sort_key(given)[1],name_sort_key(family)[1])


def keypad_person_name(contact):
    """Display a personal name, never a line label or the number being dialed."""
    first=contact.get('first_name') or ''
    last=contact.get('last_name') or ''
    if not (first or last):
        for member in contact.get('members',()):
            if member.get('first_name') or member.get('last_name'):
                first=member.get('first_name') or ''
                last=member.get('last_name') or ''
                break
    structured=' '.join(filter(None,(first,last)))
    personal=structured or contact.get('quick_name') or contact.get('search_name') or contact['name']
    clean=name_parts(personal)[0]
    clean=' '.join(re.sub(r'\([^()]*\)|\[[^\[\]]*\]', ' ',clean).split())
    if not structured and ',' in clean:
        family,given=(part.strip() for part in clean.split(',',1))
        clean=' '.join(filter(None,(given,family)))
    return clean or contact['name']


def contact_name_sort_key(contact):
    display=contact['name']
    personal=contact.get('quick_name') or contact.get('search_name') or ''
    first=contact.get('first_name') or ''
    last=contact.get('last_name') or ''
    # Grouped records can inherit structured names from a member; prefer
    # the representative's fields, then a member with real name fields.
    if not (first or last):
        for member in contact.get('members',()):
            if member.get('first_name') or member.get('last_name'):
                first=member.get('first_name') or ''
                last=member.get('last_name') or ''
                break
    category=name_sort_key(display)[0]
    given,family=personal_sort_parts(display,personal,first,last)
    if category==0 and (first or last or personal):
        category=name_sort_key(' '.join(filter(None,(first,last))) or personal)[0]
    return (category,given,family,name_sort_key(display)[1],contact['id'])


@lru_cache(maxsize=32768)
def name_match_rank(given, family, query):
    """Given-name prefix, other name-word prefix, then substring match."""
    parts=query.split()
    if not parts: return 0
    words=(given+' '+family).split()
    if all(any(word.startswith(part) for word in words) for part in parts):
        return 0 if given.startswith(parts[0]) else 1
    return 2


def search_priority(contact, key, query, favorites):
    # A favorite gets a boost only within its match tier, never above a
    # stronger prefix match or the special-name/unnamed sorting policy.
    favorite=bool(query and favorites.intersection(contact.get('member_ids',(contact['id'],))))
    return (key[0],name_match_rank(key[1],key[2],query),0 if favorite else 1)


def search_name_sort_key(contact, query, favorites=frozenset()):
    key=contact_name_sort_key(contact)
    return (*search_priority(contact,key,query,favorites),*key[1:])


def normalized_search_query(query):
    return ' '.join(name_sort_key(query)[1].split())


@lru_cache(maxsize=16384)
def dialable(value):
    try: return manual_number(value)
    except (ValueError, TypeError, AttributeError): return None



@lru_cache(maxsize=16384)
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
    """Match personal names only, including the names of grouped records."""
    parts=text.casefold().split()
    if not parts:
        return True
    # The merged display name may have been derived from a source's decorated
    # display name. Use its original records' structured names instead.
    members=c.get('members')
    if members:
        return any(matches(member,text) for member in members)
    personal=(c.get('quick_name') or c.get('search_name') or '').strip()
    if not personal:
        personal=(c.get('name') or '').strip()
        # Imports may use a company or email as the display name when no
        # personal name was supplied. Do not search that fallback metadata.
        if personal.casefold()==(c.get('company') or '').strip().casefold():
            return False
        if personal.casefold() in {e.strip().casefold() for e in (c.get('email') or '').split(',') if e.strip()}:
            return False
    # Line labels and bracketed annotations are not part of a personal name.
    personal=searchable_personal_name(personal)
    return all(part in personal for part in parts)


@lru_cache(maxsize=16384)
def searchable_personal_name(personal):
    return re.sub(r'\([^()]*\)|\[[^\[\]]*\]', ' ', name_parts(personal)[0]).casefold()

class App:
    HINT='Search first or last name'
    PERSON='👤'
    STAR='★'
    MINUS='−'
    PLUS='+'
    REFRESH='↻'

    def __init__(self, root):
        self.root=root; self.contacts=[]; self.raw_contacts=[]; self.demo=True; self.graph=None; self.busy=False; self.profile='demo'; self.messages=queue.Queue(); self.expanded=False; self.dock_hidden=False; self.main_hidden=False; self.modal=0; self.group='All Contacts'; self.sync_detail=''; self.toast_job=None; self.last_click=False; self.closing=False; self.hover_action_row=None
        self.expanded_contacts=set(); self.expanded_dock_contacts=set(); self.expanded_sidebar_contacts=set(); self.sidebar_signature=None; self.dock_suppressed=False; self.number_rows={}; self.dock_layout_jobs=[]; self.dock_layout_generation=0
        self.sort_key="name"; self.sort_reverse=False; self.row_cache={}; self.dock_signature=None; self.hover_cell=None; self.hover_overlay=None; self.hover_row=None; self.hover_original_tags=(); self.hover_leave_job=None
        self.prefs=Preferences(); self.prefs.select('demo')
        self.cfg,self.config_error=runtime_config()
        self.source_detail=''; self.last_success=None
        self.native_transition_hwnd=None; self.native_transition_disabled=False
        self.error_log=[]; self.error_window=None; self.error_text=None; self.active_diagnostics=set()
        root.report_callback_exception=self.report_callback_error
        self.alias=self.cfg.get('user_alias','').strip() or 'Randall'

        root.title('Contacts Manager'); root.geometry('1180x820'); root.minsize(620,700); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',self.close_main)
        # Set the light palette even for widgets that use Tk defaults.
        for option,value in [('background',BG),('foreground',WHITE),('highlightBackground',BG),('highlightColor',ACCENT),('activeBackground',ACCENT),('activeForeground',WHITE),('selectBackground',ACCENT),('selectForeground',WHITE)]:
            root.option_add('*'+option,value,40)
        self.icon=tk.PhotoImage(data=ICON_PNG); root.iconphoto(True,self.icon)
        self.style=ttk.Style(root); self.style.theme_use('clam'); self.images=[]; self.setup_style()

        header=tk.Frame(root,bg=GREEN,padx=22,pady=14); header.pack(fill='x')
        self.title=tk.Label(header,text=f'{self.alias} | Contacts',font=(FONT,20,'bold'),fg=PURPLE,bg=GREEN,anchor='w',justify='left')
        self.title.pack(side='left',fill='x',expand=True)
        self.title.configure(cursor='hand2'); self.title.bind('<Button-1>',lambda e:self.go_all())
        # Fixed wrapping avoids changing geometry repeatedly during border drags.
        self.title.configure(wraplength=400)
        self.more=tk.Menubutton(header,text='More Options ▾',font=(FONT,10,'bold'),bg=GREEN,fg=WHITE,activebackground=ACCENT,activeforeground=WHITE,relief='flat',cursor='hand2',bd=0,highlightthickness=0)
        self.more.pack(side='right')
        m=self.menu(self.more); self.more.configure(menu=m)
        for label,cmd in [('Connect Microsoft 365',self.connect),('Export CSV',self.export),('Restore removed contacts',self.restore_removed),('Errors',self.show_errors)]:
            m.add_command(label=label,command=cmd)
        m.add_separator(); m.add_command(label='Exit Program',foreground=RED,command=self.exit)

        searchbar=tk.Frame(root,bg=BG,padx=22); searchbar.pack(fill='x',pady=(12,8))
        self.query=tk.StringVar(); self.main_query_key=None; self.query.trace_add('write',lambda *_:self.main_query_changed())
        # A solid native entry avoids stretching a nine-slice image on every resize.
        search_field=tk.Frame(searchbar,bg=PANEL,bd=0,highlightthickness=0); search_field.pack(side='left',fill='x',expand=True,padx=(0,10))
        self.entry=tk.Entry(search_field,textvariable=self.query,font=(FONT,13,'bold'),bg=PANEL,fg=WHITE,insertbackground=WHITE,relief='flat',bd=0,highlightthickness=0,selectbackground=ACCENT,selectforeground=WHITE)
        self.entry.pack(fill='x',padx=(12,40),ipady=9)
        self.clear_search=self.search_clear_button(search_field,self.entry,self.query)
        self.placeholder(self.entry,self.query)
        # Transparent, antialiased refresh icon; no button tile or outline.
        self.refresh_image=tk.PhotoImage(data='iVBORw0KGgoAAAANSUhEUgAAABwAAAAcCAYAAAByDd+UAAACz0lEQVR4nK2WzUsWURTGf/PxQtEiIhBcuAki6DWMIkkpoSAhqH3QQqRVSNSf4L8gRh8QRKuCVkarFtJCUhRNUon+gqBNiwijmfFtcZ/zzvU6M69KBy5zZ+Y5z3O/zjk3enRtgUNaCuTAPeCFvi0AV4EI6FQ5xQcQiIRP1ay/AfwV5hzQJ7HosIKRiDvADm5WuURyYBn4Kuxx4GwTd9pDLPZEYuC8WuJhFoEvwJDeh4CP1MywSTABCuAoMAncBwZrsD+FTYArwAw1e1gnaGKXgae4WZnlFRwncCsB5UyLKuKqdTax68B8IPbLG2TiYTMJZsAAMOZhGgWN4BLw3iNfBW4AN/U/xe1RJJ+WvrWAI8Ap+e3ZR39JLXaOAS9xewfwEHgLfNf7GHCa8mQOACflfxcXJq8lbstcKZjg9mcCaGsmq8Ab4IcIcuCTmtmy138eChAkAX9JC5E+ECABpj2xzPueUu6hvVsySPScAEYJkoB/AApcpjgjwCbwQc5ZMLA6M57HwBRuRcaAJftnM7QRXPD6i3I+SPqzPbsosVT97ixDMv+9MnB7mIXBZ8p0+KdO4H+aCVvCrxX0j3FlLtyn+b67QsMEbfnWvP4IbqR7YqnBduQz4vGu+RomWGhUG8A3/RwExkXS2oeYBfq4fDvi2hB34QuikWXArAeYxhXUrIeoxWmffGwCs/rezalh4MfAK2BLoGHgDtAvRyvGfov0r1/YYfluiSvGi90wDCLgN67+bYtoBpgDbgufBy3WvzlhM/lOimtXagvroRXRFeAWrmK0cNXjnUa9RHmQYlzNbHscuXxXKDNP16oKsInO42qiX4DbAXlo67ibQTeVhYC6wDfRJVwCnsLl1jrbFGa0SQya7zR2iLaBJ8Az9l6iCtys1tm9zLUJvtetbYeyque4IF6rwaYSakwUvQTBnbCc8kpRlQ4N09P2I+gL22X40PYP+PK5wIdQ8r4AAAAASUVORK5CYII=')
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
        self.tree=ttk.Treeview(contact_list,columns=('name','company','phone','action','call'),displaycolumns=('call','name','company','phone','action'),show='headings',selectmode='browse',style='Contacts.Treeview')
        for key,label,width,minimum in [('name','Name',265,190),('company','Company',180,120),('phone','Phone',220,195),('action','',54,54),('call','',48,48)]:
            self.tree.heading(key,text=label,anchor='w' if key=='name' else 'center',command=(lambda k=key:self.sort_by(k)) if key not in ('action','call') else '')
            self.tree.column(key,width=width,minwidth=minimum,stretch=key not in ('action','call'),anchor='w' if key=='name' else 'center')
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
        self.dock_header=tk.Frame(self.dock_body,bg=GREEN); self.dock_header.pack(side='bottom',fill='x')
        self.toggle_button=self.flat_button(self.dock_header,'',self.toggle_dock,bg=GREEN,hover=ACCENT,size=11,padx=14,pady=10,anchor='w',fg=PURPLE)
        self.toggle_button.pack(side='left',fill='x',expand=True)
        self.hide_button=self.flat_button(self.dock_header,self.MINUS,self.hide_dock,bg=GREEN,hover=ACCENT,size=13,width=2,padx=6,pady=3,fg=PURPLE)
        self.hide_button.pack(side='right',padx=(0,2),pady=(2,0),anchor='ne')

        self.dock_panel=tk.Frame(self.dock_body,bg=GREEN,padx=9,pady=5)
        self.dock_title_button=self.flat_button(self.dock_panel,'Speed Dial  ▾',self.collapse,bg=GREEN,hover=ACCENT,size=12,padx=0,pady=4,anchor='w')
        self.dock_title_button.pack(fill='x',pady=(0,6))
        self.dock_query=tk.StringVar(); self.dock_query_key=None; self.dock_query.trace_add('write',lambda *_:self.dock_query_changed())
        dock_search=tk.Frame(self.dock_panel,bg=PANEL,bd=0,highlightthickness=0); dock_search.pack(fill='x',pady=(0,8))
        self.dock_entry=tk.Entry(dock_search,textvariable=self.dock_query,font=(FONT,12,'bold'),bg=PANEL,fg=WHITE,insertbackground=WHITE,relief='flat',bd=0,highlightthickness=0,selectbackground=ACCENT,selectforeground=WHITE)
        self.dock_entry.pack(fill='x',padx=(8,34),ipady=8)
        self.dock_clear_search=self.search_clear_button(dock_search,self.dock_entry,self.dock_query)
        self.placeholder(self.dock_entry,self.dock_query)
        self.dock_entry.bind('<Return>',self.dock_submit)
        self.dock_entry.bind('<KP_Enter>',self.dock_submit)
        panel=tk.Frame(self.dock_panel,bg=GREEN); panel.pack(fill='both',expand=True)
        # Size once from actual font metrics, so five complete rows fit at the
        # current DPI without introducing any window-resize callbacks.
        self.dock_name_font=tkfont.Font(root=self.root,font=(FONT,12,'bold'))
        self.dock_phone_font=tkfont.Font(root=self.root,font=(FONT,10,'bold'))
        self.dock_arrows={}
        for opened in (False,True):
            img=tk.PhotoImage(master=self.root,width=19,height=19)
            for i in range(9):
                if opened: img.put(PURPLE,to=(2+i,5+i,17-i,6+i)) if 2+i<17-i else None
                else: img.put(PURPLE,to=(5+i,2+i,6+i,17-i)) if 2+i<17-i else None
            self.dock_arrows[opened]=img
        probe=self.flat_button(panel,self.STAR,lambda:None,bg=ROW,hover=ROW,size=21,width=2,padx=2,pady=2)
        self.dock_row_height=max(self.dock_name_font.metrics('linespace')+self.dock_phone_font.metrics('linespace')+1,probe.winfo_reqheight())+8
        probe.destroy()
        self.dock_row_gap=2
        self.canvas=tk.Canvas(panel,bg=GREEN,highlightthickness=0,height=5*(self.dock_row_height+self.dock_row_gap),width=330); self.canvas.pack(side='left',fill='both',expand=True)
        self.dock_scroll=ttk.Scrollbar(panel,orient='vertical',style='Dark.Vertical.TScrollbar',takefocus=False,command=self.canvas.yview); self.dock_scroll.pack(side='right',fill='y'); self.canvas.configure(yscrollcommand=self.dock_scroll.set)
        self.inner=tk.Frame(self.canvas,bg=GREEN)
        self.inner_id=self.canvas.create_window((0,0),window=self.inner,anchor='nw')
        self.inner.bind('<Configure>',lambda _:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(self.inner_id,width=e.width))
        self.dock_notice=tk.Label(self.dock_panel,bg=GREEN,fg=WHITE,font=(FONT,9,'bold'),anchor='w'); self.dock_notice.pack(fill='x',pady=0)
        self.open_button=self.flat_button(self.dock_panel,'Open Contacts Manager',self.show,bg=GREEN,hover=ACCENT,size=11,padx=0,pady=3)
        self.open_button.pack(fill='x',pady=0)

        self.dock.bind('<Escape>',lambda e:self.collapse()); self.dock.bind('<FocusOut>',self.focus_out,add='+'); self.dock.bind('<MouseWheel>',self.wheel,add='+'); self.dock.bind('<Button-4>',self.wheel,add='+'); self.dock.bind('<Button-5>',self.wheel,add='+')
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
        if self.is_keypad_result(widget) or widget is getattr(self,'keypad_call',None):
            self.manager_text_target=self.keypad_entry
            return
        if widget is not self.keypad_entry:
            self.hide_keypad_results()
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
        if event is not None and (event.widget is self.keypad_entry or self.is_keypad_result(event.widget) or self.manager_text_target is self.keypad_entry):
            self.keypad_value.set('')
        self.hide_keypad_results()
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
        if widget is self.entry or widget is self.manager_text_target or (self.is_keypad_result(widget) and self.manager_text_target is self.keypad_entry):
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
            self.clear_icons = [tk.PhotoImage(data=i) for i in ['iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAABvUlEQVR4nL2VTUoDQRCFvxkTg4ogeAOP4A1ciTuvYIiiguBN3KrZCN7ApSi4EFzoJlvRrUt/EP8wM+NiXmU6PT2TbGJB6KS68l5V9avuaH/lmklaPFH0/yBoVPgjhzwZgTEFZPqejkuQOcCR4/MtHpWA3yIDWwTOgAMBR86em1wKbAAXwHII06/AMjoF1uSbA7bIW5GKsAn8ApvAseLOgSXgXclkoQrM7rV+OiCJ4qc98B/FPshfKtO1VCD7wKxAvrSiShKtRwJvAbeq+MvNPkRgG7FA8Eg+gF4AfBV40f+GlBRSkZFMeSR9VYaqaAF3deCWacgyBRvJgWL7+sTA5SjwOgIjsf2efhtxBDwCz+RdCM3ISAKT4hZwQiHPacffdSry56SWoEEhRTvQBnBFLs0m8A10GJZwiSR0yNZrV+emlnXgTTEdyhK2ia+UqR1WOwC+KvCmQDOGJZwAexTTPgAM2a7WkM77FOrqAjOK3QbmKURQS7ADPAE3lKXoS/iQXE1t4FVxgwqimidzTuXb9eHr3L3GFwResqr3ICa/FgwoNESZs2+Zj/3guH2sHCJnvyqJSoJxgMeKnfij/wfNjIwDxOfxSwAAAABJRU5ErkJggg==', 'iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAABvUlEQVR4nL2VTUoDQRCFvxkTg4ogeAOP4A1ciTuvYIiiguBN3KrZCN7ApSi4EFzoJlvRrUt/EP8wM+NiXmU6PT2TbGJB6KS68l5V9avuaH/lmklaPFH0/yBoVPgjhzwZgTEFZPqejkuQOcCR4/MtHpWA3yIDWwTOgAMBR86em1wKbAAXwHII06/AMjoF1uSbA7bIW5GKsAn8ApvAseLOgSXgXclkoQrM7rV+OiCJ4qc98B/FPshfKtO1VCD7wKxAvrSiShKtRwJvAbeq+MvNPkRgG7FA8Eg+gF4AfBV40f+GlBRSkZFMeSR9VYaqaAF3deCWacgyBRvJgWL7+sTA5SjwOgIjsf2efhtxBDwCz+RdCM3ISAKT4hZwQiHPacffdSry56SWoEEhRTvQBnBFLs0m8A10GJZwiSR0yNZrV+emlnXgTTEdyhK2ia+UqR1WOwC+KvCmQDOGJZwAexTTPgAM2a7WkM77FOrqAjOK3QbmKURQS7ADPAE3lKXoS/iQXE1t4FVxgwqimidzTuXb9eHr3L3GFwResqr3ICa/FgwoNESZs2+Zj/3guH2sHCJnvyqJSoJxgMeKnfij/wfNjIwDxOfxSwAAAABJRU5ErkJggg==']]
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

    def setup_style(self):
        s=self.style
        self.flat_styles={}
        # Clam's solid native elements paint directly into their target bounds.
        # Unlike nine-slice image elements, they require no image stretching
        # during native window resize/restore. Give every state a light fill.
        s.configure('.',background=BG,foreground=WHITE,fieldbackground=BG,
                    bordercolor=BG,lightcolor=BG,darkcolor=BG,troughcolor=PANEL)
        for name,base,hover in [('Rounded',PANEL,'#e2d9f5'),('Primary',PURPLE,PURPLE_HOVER)]:
            self.solid_button_style(name+'.TButton',base,hover,
                                    ON_PURPLE if name=='Primary' else WHITE,10,12,8,'center',None)
        for name,padding in [('Rounded',(12,9)),('Search',(12,9,40,9))]:
            style=name+'.TEntry'
            s.configure(style,foreground=WHITE,fieldbackground=PANEL,insertcolor=WHITE,
                        background=BG,bordercolor=PANEL,lightcolor=PANEL,darkcolor=PANEL,
                        padding=padding,borderwidth=0,selectbackground=ACCENT,selectforeground=WHITE)
            s.map(style,fieldbackground=[('focus','#f5f0fe'),('!focus',PANEL)],
                  bordercolor=[('focus',ACCENT),('!focus',PANEL)])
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
            self.style.configure(style,background='#a39ab5',troughcolor=PANEL,
                                 bordercolor=PANEL,lightcolor='#a39ab5',darkcolor='#a39ab5',
                                 arrowcolor=WHITE,arrowsize=14,gripcount=0,sliderlength=24)
            colors=[('disabled','#d3cddd'),('pressed','#7041c4'),('active','#8e70ce'),('!disabled','#a39ab5')]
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

    def solid_button_style(self,style,bg,hover,fg,size,padx,pady,anchor,width):
        s=self.style
        s.layout(style,[('Button.border',{'sticky':'nsew','children':[
            ('Button.padding',{'sticky':'nsew','children':[('Button.label',{'sticky':'nsew'})]})]})])
        s.configure(style,foreground=fg,font=(FONT,size,'bold'),padding=(padx,pady),
                    anchor=anchor,background=bg,width=width or 0,relief='flat',borderwidth=0,
                    bordercolor=bg,lightcolor=bg,darkcolor=bg)
        colors=[('disabled',bg),('pressed',hover),('active',hover),('!disabled',bg)]
        s.map(style,background=colors,bordercolor=colors,lightcolor=colors,darkcolor=colors,
              relief=[('!disabled','flat')],foreground=[('disabled',MUTED)])

    def flat_style(self,bg=None,hover=None,size=11,width=None,padx=8,pady=4,anchor='center',fg=WHITE):
        bg=bg or PANEL; hover=hover or ACCENT
        key=(bg,hover,size,padx,pady,anchor,fg,width)
        if key not in self.flat_styles:
            style='Flat'+str(len(self.flat_styles))+'.TButton'
            self.solid_button_style(style,bg,hover,fg,size,padx,pady,anchor,width)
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
        self.flat_button(self.tabs_inner,self.PLUS,self.new_group,bg=BG,hover=ACCENT,size=23,padx=10,pady=1,fg=PURPLE).pack(side='left')
        self.register_search_input(self.tabs_inner)
        self.tab_scroll()

    def select_group(self,group):
        if self.group!=group:
            self.group=group; self.clear_hover(); self.render_tabs()
        self.render()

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

    def record_error(self,category,detail):
        # Session-only, bounded diagnostics. Never write auth data to disk.
        detail=re.sub(r'(?i)(Bearer\s+)[^\s,;]+',r'\1[redacted]',str(detail))[:4000]
        stamp=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for i,row in enumerate(self.error_log):
            if row[1:3]==(category,detail):
                self.error_log.pop(i)
                self.error_log.append((stamp,category,detail,row[3]+1)); break
        else:
            self.error_log.append((stamp,category,detail,1))
        del self.error_log[:-200]
        self.render_errors()

    def report_callback_error(self,kind,value,tb):
        self.record_error('Application',f'{kind.__name__}: {value}')

    def render_errors(self):
        if self.error_text is None or not self.error_text.winfo_exists(): return
        text=self.error_text
        text.configure(state='normal'); text.delete('1.0','end')
        if not self.error_log: text.insert('end','No errors recorded in this session.')
        for stamp,category,detail,count in reversed(self.error_log):
            text.insert('end',f'{stamp}  |  {category}'+(f'  ({count} occurrences)' if count>1 else '')+'\n'+detail+'\n\n')
        text.configure(state='disabled')

    def show_errors(self):
        if self.error_window is not None and self.error_window.winfo_exists():
            self.error_window.lift(); self.error_window.focus_force(); return
        w=self.dialog_window('Errors',self.root); self.error_window=w
        w.resizable(True,True); w.minsize(440,250)
        tk.Label(w,text='Application diagnostics • current session',bg=BG,fg=MUTED,font=(FONT,10),anchor='w').pack(fill='x',padx=16,pady=(10,4))
        panel=tk.Frame(w,bg=BG); panel.pack(fill='both',expand=True,padx=16,pady=6)
        text=tk.Text(panel,bg=PANEL,fg=WHITE,wrap='word',height=16,width=74,font=(FONT,11),relief='flat',bd=0,padx=9,pady=8,selectbackground=ACCENT,selectforeground=WHITE)
        scroll=ttk.Scrollbar(panel,orient='vertical',command=text.yview,style='Dark.Vertical.TScrollbar'); text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y'); text.pack(side='left',fill='both',expand=True); self.error_text=text
        buttons=tk.Frame(w,bg=BG); buttons.pack(fill='x',padx=16,pady=(0,12))
        def close():
            self.error_window=None; self.error_text=None; w.destroy()
        def copy():
            self.root.clipboard_clear(); self.root.clipboard_append(text.get('1.0','end-1c'))
        self.btn(buttons,'Close',close,True).pack(side='right')
        self.btn(buttons,'Copy errors',copy).pack(side='right',padx=(0,8))
        w.protocol('WM_DELETE_WINDOW',close); w.bind('<Escape>',lambda e:close())
        self.render_errors(); w.deiconify(); w.lift(); w.focus_force()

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
        if self.sort_key=='name':
            # Keep special names and placeholders below alphabetic names even
            # when the user reverses the alphabetical direction.
            query=normalized_search_query(q)
            buckets={}
            favorites=set(self.favorites())
            for c in visible:
                key=contact_name_sort_key(c)
                buckets.setdefault(search_priority(c,key,query,favorites),[]).append((key[1:],c))
            return [c for bucket in sorted(buckets) for _,c in sorted(buckets[bucket],key=lambda pair:pair[0],reverse=self.sort_reverse)]
        present=[c for c in visible if sort_value(c)]
        missing=[c for c in visible if not sort_value(c)]
        return sorted(present,key=lambda c:(sort_value(c),contact_name_sort_key(c)),reverse=self.sort_reverse)+missing

    def update_headings(self):
        for key,label in [('name','Name'),('company','Company'),('phone','Phone')]:
            self.tree.heading(key,text=label+('  ▼' if self.sort_reverse else '  ▲') if key==self.sort_key else label)

    def sort_by(self,key):
        self.sort_reverse=not self.sort_reverse if self.sort_key==key else False
        self.sort_key=key; self.update_headings(); self.render(); self.tree.yview_moveto(0)

    def main_query_changed(self):
        key=' '.join(self.search_text(self.query).casefold().split())
        if key!=self.main_query_key:
            self.main_query_key=key
            self.render()

    def dock_query_changed(self):
        key=' '.join(self.search_text(self.dock_query).casefold().split())
        if key!=self.dock_query_key:
            self.dock_query_key=key
            self.render_dock()

    def render(self):
        if not hasattr(self,'tree'): return
        self.clear_hover(); view=self.tree.yview()
        # Keep existing Tk rows and selection instead of deleting/recreating
        # the entire list on a filter, sort, or expansion. Only changed cells
        # are sent through the Python/Tcl boundary.
        rows={}; number_rows={}
        favorites=set(self.favorites()); group_members=set(self.prefs.groups.get(self.group,[]))
        for n,c in enumerate(self.visible_contacts()):
            cid=c['id']; members=c.get('member_ids',(cid,)); multi=len(c['phones'])>1
            favorite=bool(favorites.intersection(members)); grouped=bool(group_members.intersection(members))
            custom=self.group not in ('All Contacts','Favorites')
            action=(self.PERSON if grouped else self.PLUS) if custom else (self.STAR if favorite else self.PLUS)
            prefix=self.STAR+'  ' if self.group=='Favorites' or favorite else self.PERSON+'  ' if custom and grouped else ''
            arrow=('▼  ' if cid in self.expanded_contacts else '▶  ') if multi else ''
            phone=f'{len(c["phones"])} numbers' if multi else aligned_phone(c['phones'][0]) if c['phones'] else ''
            stripe='even' if n%2==0 else 'odd'
            rows[cid]=((arrow+prefix+c['name'],c['company'],phone,action,PHONE_ICON if len(c['phones'])==1 and dialable(c['phones'][0]) else ''),stripe)
            if multi and cid in self.expanded_contacts:
                for i,line in enumerate(c['lines']):
                    iid=f'line:{cid}:{i}'; number_rows[iid]=dict(c,phones=[line['number']])
                    rows[iid]=(('    ↳ '+(' / '.join(line['labels']) or 'Phone'),'',aligned_phone(line['number']),'',PHONE_ICON if dialable(line['number']) else ''),stripe)
        # Filtered rows can be detached, not destroyed; reuse them when
        # the search clears. Prune only rows whose backing record vanished.
        valid=set(self.contact_by_id)
        for c in self.contacts:
            if len(c['phones'])>1:
                valid.update(f'line:{c["id"]}:{i}' for i in range(len(c.get('lines',[]))))
        removed=self.row_cache.keys()-valid
        if removed:
            self.tree.delete(*removed)
            for iid in removed: self.row_cache.pop(iid,None)
        for iid,(values,stripe) in rows.items():
            previous=self.row_cache.get(iid)
            if previous is None:
                self.tree.insert('','end',iid=iid,values=values,tags=(stripe,))
            elif previous!=(values,stripe):
                self.tree.item(iid,values=values,tags=(stripe,))
        hidden_selection=[iid for iid in self.tree.selection() if iid not in rows]
        if hidden_selection: self.tree.selection_remove(*hidden_selection)
        if tuple(rows)!=self.tree.get_children(): self.tree.set_children('',*rows)
        self.row_cache.update(rows); self.number_rows=number_rows
        if view: self.tree.yview_moveto(view[0])

    def clear_hover(self):
        if self.hover_row is None and self.hover_cell is None: return
        row=self.hover_row
        self.hover_row=None; self.hover_action_row=None; self.hover_cell=None
        if row and self.tree.exists(row):
            self.tree.item(row,tags=self.hover_original_tags)
        self.hover_original_tags=()
        if self.hover_overlay is not None: self.hover_overlay.place_forget()
        if self.hover_resize_binding is not None:
            self.tree.unbind('<Configure>',self.hover_resize_binding)
            self.hover_resize_binding=None

    def tree_column(self,x):
        # Resolve the visible column to its semantic ID; column order is a
        # presentation detail, not a hard-coded action index.
        column=self.tree.identify_column(x)
        return self.tree.column(column,'id') if column and column!='#0' else ''

    def tree_motion(self,e):
        self.update_tree_hover(e.x,e.y)

    def update_tree_hover(self,x,y):
        row=self.tree.identify_row(y) if self.tree.identify_region(x,y)=='cell' else ''
        column=self.tree_column(x) if row else ''
        cell=column if row and ((column=='action' and row not in self.number_rows) or (column=='call' and self.tree.set(row,'call'))) else None
        if row==self.hover_row and cell==self.hover_cell: return
        if row!=self.hover_row:
            self.clear_hover()
            if row:
                self.hover_row=row; self.hover_original_tags=self.tree.item(row,'tags')
                tag='hover-even' if 'even' in self.hover_original_tags else 'hover-odd'
                self.tree.item(row,tags=(tag,))
                if self.hover_resize_binding is None:
                    self.hover_resize_binding=self.tree.bind('<Configure>',lambda e:self.clear_hover(),add='+')
        self.hover_cell=cell; self.hover_action_row=row if cell else None
        if not cell:
            self.hover_overlay.place_forget(); return
        bbox=self.tree.bbox(row,cell)
        if not bbox: return
        x,y,w,h=bbox
        if cell=='call':
            # Fill the full visible hit box, not just the phone glyph.
            bg=PURPLE; fg=ON_PURPLE; text=PHONE_ICON
        else:
            bg=ACCENT if row in self.tree.selection() else ROW_HOVER if 'even' in self.hover_original_tags else ALT_HOVER
            fg=RED if self.current_action_mode(row).startswith('remove') else PURPLE
            text=self.current_action_text(row,hovered=True)
        self.hover_overlay.configure(bg=bg,fg=fg,text=text)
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
        cid=self.hover_action_row; cell=self.hover_cell; self.clear_hover()
        c=self.contact_by_id.get(cid)
        if cell=='call':
            target=self.number_rows.get(cid,c)
            if target and len(target['phones'])==1 and dialable(target['phones'][0]): self.call(target,self.root)
        elif c: self.perform_row_action(c)
        return 'break'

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
        return self.contact_by_id.get(ids[0]) if ids else None

    def tree_click(self,e):
        if self.tree.identify_region(e.x,e.y)!='cell': return
        cid=self.tree.identify_row(e.y); col=self.tree_column(e.x)
        c=self.contact_by_id.get(cid)
        if col=='call':
            target=self.number_rows.get(cid,c)
            if target and len(target['phones'])==1 and dialable(target['phones'][0]):
                self.call(target,self.root)
            return 'break'
        if c and col=='action': self.perform_row_action(c)
        elif c and col in ('name','phone') and len(c['phones'])>1:
            if cid in self.expanded_contacts: self.expanded_contacts.remove(cid)
            else: self.expanded_contacts.add(cid)
            self.render()

    def tree_double(self,e):
        if self.tree.identify_region(e.x,e.y)=='cell' and self.tree_column(e.x) not in ('action','call'):
            c=self.selected()
            if c and (len(c['phones'])<=1 or self.tree_column(e.x)=='company'): self.selected_call()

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

    def remove_group(self,group,c):
        parent=self.dock if self.expanded and self.dock.winfo_ismapped() else self.root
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
        m.add_cascade(label=f'{self.MINUS}  Remove',menu=removes,foreground=WHITE,activeforeground=RED,activebackground='#eee8fb'); m.add_separator(); m.add_command(label='Delete User',foreground=RED,command=lambda:self.delete(c))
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
        yes_button=self.flat_button(buttons,'Yes',yes,bg=BG,hover='#fce5e9',fg=RED,size=11); yes_button.pack(side='right',padx=(8,0))
        no=self.btn(buttons,'No',w.destroy,True); no.pack(side='right'); self.run_dialog(w,parent,focus=no); return result[0]

    def alert(self,title,text,parent=None,**_):
        if title!='Demo':
            self.record_error(title,text)
            # Validation remains visible in an open edit dialog without a nested error popup.
            if parent is not None and parent not in (self.root,self.dock):
                label=getattr(parent,'validation_notice',None)
                if label is None:
                    label=tk.Label(parent,bg=BG,fg=RED,wraplength=400,justify='left'); label.pack(fill='x',padx=16,pady=(0,6)); parent.validation_notice=label
                label.configure(text='Check input • More Options > Errors')
            else: self.toast('See More Options > Errors')
            return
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
        if self.keypad_choices or (getattr(self,'keypad_query_signature',None) is not None): self.update_keypad_results()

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
        self.keypad_selected=None; self.keypad_selecting=False
        entry.pack(fill='x',ipady=4,pady=(0,3))
        hint=tk.Label(keypad_heading,text='Name or phone number',bg=PANEL,fg=MUTED,font=(FONT,9,'bold'),wraplength=175,justify='right')
        hint.pack(side='right'); self.keypad_hint=hint
        def append(char):
            if self.keypad_selected is not None: self.keypad_value.set('')
            if entry.selection_present(): entry.delete('sel.first','sel.last')
            entry.insert('insert',char); self.keypad_focus()
        def backspace():
            if self.keypad_selected is not None: self.keypad_value.set('')
            elif entry.selection_present(): entry.delete('sel.first','sel.last')
            elif entry.index('insert')>0: entry.delete(entry.index('insert')-1)
            self.keypad_focus()
        def clear():
            self.keypad_value.set(''); self.keypad_focus()
        def submit(event=None):
            if self.keypad_choices:
                self.keypad_choose()
                return 'break'
            if self.keypad_selected is not None:
                # Enter can select a suggestion, but only the Call button dials it.
                if event is not None: return 'break'
                name,number,_label=self.keypad_selected
                self.call({'name':name,'phones':[number]},self.root)
                return 'break'
            try: number=manual_number(self.keypad_value.get())
            except ValueError as e:
                self.record_error('Call',str(e))
                hint.configure(text='Enter a valid full phone number',fg=RED); self.keypad_focus(); return 'break'
            self.call({'name':number,'phones':[number]},self.root)
            return 'break'
        self.keypad_choices=[]; self.keypad_choice_index=0; self.keypad_cards=[]
        self.keypad_details=[]; self.keypad_card_indices=[]; self.keypad_card_content=[]
        self.keypad_groups=[]; self.keypad_expanded=set(); self.keypad_total=0
        self.keypad_index_source=None; self.keypad_index=[]; self.keypad_query_signature=None
        self.keypad_overlay_visible=False; self.keypad_rendering=False
        self.keypad_results=tk.Frame(parent,bg=GREEN,highlightthickness=1,highlightbackground=ACCENT,bd=0)
        heading=tk.Frame(self.keypad_results,bg=GREEN); heading.pack(fill='x',padx=8,pady=(5,4))
        tk.Label(heading,text='Select a number',bg=GREEN,fg=PURPLE,font=(FONT,11,'bold'),anchor='w').pack(side='left')
        self.keypad_result_count=tk.Label(heading,bg=GREEN,fg=MUTED,font=(FONT,9,'bold')); self.keypad_result_count.pack(side='right')
        body=tk.Frame(self.keypad_results,bg=GREEN); body.pack(fill='both',expand=True,padx=4,pady=(0,4))
        self.keypad_canvas=tk.Canvas(body,bg=GREEN,highlightthickness=0,bd=0,height=1,width=1,takefocus=False)
        self.keypad_scroll=ttk.Scrollbar(body,orient='vertical',style='Dark.Vertical.TScrollbar',takefocus=False,command=self.keypad_canvas.yview)
        self.keypad_scroll.pack(side='right',fill='y'); self.keypad_canvas.pack(side='left',fill='both',expand=True)
        self.keypad_canvas.configure(yscrollcommand=self.keypad_scrolled)
        self.keypad_inner=tk.Frame(self.keypad_canvas,bg=GREEN)
        self.keypad_canvas_item=self.keypad_canvas.create_window((0,0),window=self.keypad_inner,anchor='nw',height=1)
        self.keypad_canvas.bind('<Configure>',self.keypad_canvas_resize)
        self.keypad_result_name_font=tkfont.Font(root=self.root,font=(FONT,12,'bold'))
        self.keypad_result_phone_font=tkfont.Font(root=self.root,font=(FONT,10,'bold'))
        self.keypad_result_height=max(44,self.keypad_result_name_font.metrics('linespace')+self.keypad_result_phone_font.metrics('linespace')+10)
        self.keypad_stride=self.keypad_result_height+2
        self.keypad_canvas.configure(yscrollincrement=self.keypad_stride)
        for widget in (self.keypad_results,heading,body,self.keypad_canvas,self.keypad_inner,self.keypad_scroll):
            for event in ('<MouseWheel>','<Button-4>','<Button-5>'): widget.bind(event,self.keypad_results_wheel,add='+')
        self.keypad_value.trace_add('write',self.keypad_input_changed)
        entry.bind('<FocusIn>',lambda e:self.update_keypad_results(),add='+')
        entry.bind('<Down>',lambda e:self.keypad_move(1))
        entry.bind('<Up>',lambda e:self.keypad_move(-1))
        keys=tk.Frame(parent,bg=PANEL); self.keypad_keys_frame=keys; keys.pack(fill='x',pady=(0,5))
        self.keypad_keys={}
        for col in range(3): keys.columnconfigure(col,weight=1,uniform='keys')
        for i,char in enumerate('123456789+0⌫'):
            cmd=backspace if char=='⌫' else lambda ch=char:append(ch)
            b=self.flat_button(keys,char,cmd,bg=ROW,hover=ACCENT,size=15,padx=2,pady=0)
            b.grid(row=i//3,column=i%3,sticky='ew',padx=2,pady=1); self.keypad_keys[char]=b
        controls=tk.Frame(parent,bg=PANEL); controls.pack(fill='x')
        self.keypad_clear=self.flat_button(controls,'Clear',clear,bg=PANEL,hover=ROW_HOVER,size=10,padx=6,pady=3)
        self.keypad_clear.pack(side='left')
        self.keypad_call=self.flat_button(controls,'☎  Call',submit,bg=PURPLE,hover=PURPLE_HOVER,size=11,padx=8,pady=3,fg=ON_PURPLE)
        self.keypad_call.pack(side='right',fill='x',expand=True,padx=(8,0))
        entry.bind('<Return>',submit); entry.bind('<KP_Enter>',submit)

    def is_keypad_result(self,widget):
        panel=getattr(self,'keypad_results',None)
        while widget is not None:
            if widget is panel and panel is not None: return True
            widget=getattr(widget,'master',None)
        return False

    def hide_keypad_results(self):
        if hasattr(self,'keypad_results'):
            if self.keypad_overlay_visible:
                self.keypad_results.place_forget()
            self.keypad_overlay_visible=False
            self.keypad_query_signature=None
            self.keypad_choices=[]; self.keypad_details=[]; self.keypad_choice_index=0
            self.keypad_groups=[]; self.keypad_expanded.clear(); self.keypad_total=0

    def keypad_results_wheel(self,event):
        self.keypad_canvas.yview_scroll(-1 if getattr(event,'num',0)==4 or getattr(event,'delta',0)>0 else 1,'units')
        return 'break'

    def keypad_canvas_resize(self,event):
        self.keypad_canvas.itemconfigure(self.keypad_canvas_item,width=event.width)
        self.keypad_paint_cards()

    def keypad_scrolled(self,first,last):
        self.keypad_scroll.set(first,last)
        self.keypad_paint_cards()

    def keypad_build_index(self):
        # Contact lists are replaced, never mutated in place, by apply_preferences.
        # Cache ordering and callable lines once per contact snapshot.
        if self.keypad_index_source is self.contacts: return
        index=[]
        for c in sorted(self.contacts,key=self.dock_sort_key):
            lines=[]
            personal=keypad_person_name(c)
            for line in c.get('lines',[]):
                number=line['number']
                if not dialable(number): continue
                label=' / '.join(line['labels'])
                lines.append((c.get('quick_name') or c['name'],label,number,c['name'],personal,'line',c['id'],0))
            if lines: index.append((c,lines,contact_name_sort_key(c)))
        self.keypad_index=index
        self.keypad_index_source=self.contacts
        self.keypad_query_signature=None

    def keypad_create_card(self):
        # A maximum of six persistent cards covers four visible rows plus
        # overscan. The scroll region represents the entire result list.
        slot=len(self.keypad_cards)
        row=tk.Frame(self.keypad_inner,bg=ROW,padx=8,pady=4,height=self.keypad_result_height,cursor='hand2')
        row.pack_propagate(False)
        arrow=tk.Label(row,text='›',bg=ROW,fg=PURPLE,font=(FONT,22,'bold'),cursor='hand2'); arrow.pack(side='right',padx=(4,0))
        info=tk.Frame(row,bg=ROW,cursor='hand2'); info.pack(side='left',fill='both',expand=True)
        top=tk.Label(info,bg=ROW,fg=WHITE,font=self.keypad_result_name_font,anchor='w',cursor='hand2'); top.pack(fill='x')
        sub=tk.Label(info,bg=ROW,fg=MUTED,font=self.keypad_result_phone_font,anchor='w',cursor='hand2'); sub.pack(fill='x')
        widgets=(row,arrow,info,top,sub)
        self.keypad_cards.append((widgets,ROW)); self.keypad_card_indices.append(None); self.keypad_card_content.append(None)
        for widget in widgets:
            widget.bind('<Enter>',lambda e,slot=slot:self.keypad_slot_select(slot))
            widget.bind('<ButtonRelease-1>',lambda e,slot=slot:self.keypad_slot_choose(slot))
            for event in ('<MouseWheel>','<Button-4>','<Button-5>'): widget.bind(event,self.keypad_results_wheel,add='+')
        if hasattr(self,'search_input_tag'): self.register_search_input(row)

    def keypad_slot_select(self,slot):
        index=self.keypad_card_indices[slot]
        if index is not None and self.keypad_overlay_visible and index<len(self.keypad_choices): self.keypad_select(index,scroll=False)

    def keypad_slot_choose(self,slot):
        index=self.keypad_card_indices[slot]
        if index is not None and self.keypad_overlay_visible and index<len(self.keypad_choices): return self.keypad_choose_index(index)
        return 'break'

    def keypad_paint_cards(self):
        if self.keypad_rendering or not self.keypad_overlay_visible: return
        self.keypad_rendering=True
        try:
            count=len(self.keypad_details)
            if not count: return
            first=max(0,min(count-1,int(self.keypad_canvas.canvasy(0)//self.keypad_stride)))
            start=max(0,first-1); end=min(count,first+5)
            while len(self.keypad_cards)<min(6,count): self.keypad_create_card()
            pool=len(self.keypad_cards)
            wanted={i%pool:i for i in range(start,end)}
            for slot,(widgets,_) in enumerate(self.keypad_cards):
                index=wanted.get(slot)
                row,arrow,info,top,sub=widgets
                if index is None:
                    if self.keypad_card_indices[slot] is not None: row.place_forget()
                    self.keypad_card_indices[slot]=None
                    continue
                name,label,number,_,_personal,kind,cid,count_lines=self.keypad_details[index]
                opened=kind=='group' and cid in self.keypad_expanded
                content=(name,label,number,kind,opened,count_lines)
                if self.keypad_card_content[slot]!=content:
                    if kind=='group':
                        title=name; subtitle=f'{count_lines} numbers · '+('collapse' if opened else 'expand')
                        glyph='⌄' if opened else '›'
                    elif kind=='child':
                        title='    '+(label or 'Phone'); subtitle='    '+format_phone(number); glyph='›'
                    else:
                        title=name; subtitle=(label+' · ' if label else '')+format_phone(number); glyph='›'
                    top.configure(text=self.dock_fit(title,self.keypad_result_name_font,245))
                    sub.configure(text=self.dock_fit(subtitle,self.keypad_result_phone_font,245))
                    arrow.configure(text=glyph)
                    self.keypad_card_content[slot]=content
                color=ACCENT if index==self.keypad_choice_index else (ROW if index%2==0 else ALT)
                if row.cget('bg')!=color:
                    for widget in widgets: widget.configure(bg=color)
                if self.keypad_card_indices[slot]!=index:
                    row.place(x=0,y=index*self.keypad_stride,relwidth=1,height=self.keypad_result_height)
                    self.keypad_card_indices[slot]=index
        finally:
            self.keypad_rendering=False

    def keypad_input_changed(self,*_):
        if not self.keypad_selecting:
            self.keypad_selected=None
        self.update_keypad_results()

    def update_keypad_results(self):
        if not hasattr(self,'keypad_keys_frame'): return
        if self.keypad_selected is not None:
            # Focusing or refreshing must not reopen the overlay for a chosen name.
            self.hide_keypad_results()
            label=self.keypad_selected[2]
            self.keypad_hint.configure(text='Ready to call'+(' · '+label if label else ''),fg=PURPLE)
            return
        q=self.keypad_value.get().strip()
        if not any(ch.isalpha() for ch in q):
            self.keypad_hint.configure(text='Name or phone number',fg=MUTED)
            self.hide_keypad_results(); return
        self.keypad_build_index()
        favorites=frozenset(self.favorites())
        signature=(q.casefold(),favorites)
        if signature==self.keypad_query_signature: return
        query=normalized_search_query(q)
        buckets={}
        for c,lines,key in self.keypad_index:
            if not matches(c,q): continue
            buckets.setdefault(search_priority(c,key,query,favorites),[]).append((c,lines))
        groups=[item for bucket in sorted(buckets) for item in buckets[bucket]]
        if not groups:
            self.hide_keypad_results(); self.keypad_query_signature=signature
            self.keypad_hint.configure(text='No callable contacts',fg=MUTED); return
        self.keypad_hint.configure(text='Name or phone number',fg=MUTED)
        self.keypad_query_signature=signature
        self.keypad_total=len(groups)
        self.keypad_groups=groups[:150]
        self.keypad_expanded.intersection_update(c['id'] for c,_ in self.keypad_groups)
        self.keypad_rebuild_rows(reset=True)

    def keypad_rebuild_rows(self,reset=False):
        # Expand only the selected group, retaining the virtual card pool.
        details=[]
        for c,lines in self.keypad_groups:
            if len(lines)==1:
                details.append(lines[0]); continue
            name,_,_,display,personal,*_=lines[0]
            details.append((name,'',None,display,personal,'group',c['id'],len(lines)))
            if c['id'] in self.keypad_expanded:
                details.extend((*line[:5],'child',line[6],0) for line in lines)
        self.keypad_details=details
        self.keypad_choices=[(display if number is None else display+(' · '+label if label else '')+' · '+format_phone(number),number) for _,label,number,display,_,_,_,_ in details]
        if reset: self.keypad_choice_index=0
        else: self.keypad_choice_index=min(self.keypad_choice_index,len(details)-1)
        total=self.keypad_total
        self.keypad_result_count.configure(text=f'{total} matches' if total<=150 else f'150 of {total} · refine')
        height=len(details)*self.keypad_stride
        self.keypad_canvas.configure(height=min(4,len(details))*self.keypad_stride,scrollregion=(0,0,1,height))
        self.keypad_canvas.itemconfigure(self.keypad_canvas_item,height=height)
        if reset: self.keypad_canvas.yview_moveto(0)
        if not self.keypad_overlay_visible:
            self.keypad_results.place(in_=self.keypad_keys_frame,relx=0,rely=0,relwidth=1,anchor='nw')
            self.keypad_results.lift(); self.keypad_overlay_visible=True
        self.keypad_paint_cards()

    def keypad_select(self,index,scroll=True,reset=False):
        if not self.keypad_choices: return
        self.keypad_choice_index=max(0,min(len(self.keypad_choices)-1,index))
        if scroll:
            height=len(self.keypad_choices)*self.keypad_stride
            top=self.keypad_choice_index*self.keypad_stride; bottom=top+self.keypad_stride
            canvas=self.keypad_canvas; start=canvas.canvasy(0); visible=canvas.winfo_height()
            if top<start: canvas.yview_moveto(top/height)
            elif bottom>start+visible: canvas.yview_moveto(max(0,(bottom-visible)/height))
        self.keypad_paint_cards()

    def keypad_move(self,step):
        if not self.keypad_choices: return
        self.keypad_select(self.keypad_choice_index+step)
        return 'break'

    def keypad_choose_index(self,index):
        if self.keypad_choices:
            self.keypad_select(index,scroll=False); self.keypad_choose()
        return 'break'

    def keypad_choose(self):
        if not self.keypad_choices: return
        _,label,number,_,name,kind,cid,_=self.keypad_details[self.keypad_choice_index]
        if kind=='group':
            if cid in self.keypad_expanded: self.keypad_expanded.remove(cid)
            else: self.keypad_expanded.add(cid)
            self.keypad_rebuild_rows()
            self.keypad_select(self.keypad_choice_index)
            self.keypad_focus()
            return
        self.keypad_selected=(name,number,label)
        self.keypad_selecting=True
        try:
            self.keypad_value.set(name)
        finally:
            self.keypad_selecting=False
        self.keypad_entry.icursor('end'); self.keypad_focus()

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
            try: call_url(number)
            except ValueError as e: self.alert('Call',str(e),parent=parent); return
            # Never block Tk while Windows or the fallback browser launches.
            def worker():
                try: launch_call(number)
                except Exception as e: self.messages.put(('call_error',str(e)))
            threading.Thread(target=worker,daemon=True).start()
            self.toast('Opening Teams for '+c['name'])
        finally:
            self.modal-=1

    def workarea(self):
        if os.name=='nt':
            from ctypes import wintypes
            rect=wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0): return rect.right,rect.bottom
        return self.root.winfo_screenwidth(),self.root.winfo_screenheight()-45

    def speed_call_button(self,parent,rowbg,c,owner,number_only=False):
        b=self.flat_button(parent,PHONE_ICON,lambda:self.call(c,owner),bg=rowbg,hover=ACCENT,size=18,width=2,padx=2,pady=1,fg=PURPLE)
        b.bind('<Button-3>',lambda e:self.speed_context(e,c,owner,number_only))
        return b

    def dock_action_button(self,parent,rowbg,c,fav):
        command=(lambda:self.remove_group('Favorites',c)) if fav else (lambda:self.add_group('Favorites',c))
        return self.flat_button(parent,self.STAR if fav else self.PLUS,command,bg=rowbg,hover=rowbg,size=21,width=2,padx=2,pady=2,fg=PURPLE)

    def bind_dock_row_hover(self,row,info,top,sub,button,rowbg,fav):
        # Row highlighting follows the pointer across child widgets without
        # flashing or rebuilding the contact list. The action gets its own glyph.
        hoverbg=ROW_HOVER if rowbg==ROW else ALT_HOVER
        def paint(active,action=False):
            color=hoverbg if active else rowbg
            for widget in (row,info,top,sub): widget.configure(bg=color)
            text=(self.MINUS if fav else self.STAR) if action else (self.STAR if fav else self.PLUS)
            button.configure(text=text,style=self.flat_style(bg=color,hover=('#ddd0f7' if action else color),size=21,width=2,padx=2,pady=2,fg=RED if action and fav else PURPLE))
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
        return contact_name_sort_key(contact)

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
        favorites=frozenset(self.favorites())
        query=normalized_search_query(q)
        items=sorted((c for c in self.contacts if matches(c,q)),key=lambda c:search_name_sort_key(c,query,favorites)) if q else self.favorite_contacts()
        signature=(self.profile,q,items,frozenset(self.expanded_dock_contacts),favorites)
        if signature!=self.dock_signature:
            self.dock_signature=signature
            self.render_speed_rows(self.inner,items,self.expanded_dock_contacts,self.toggle_dock_contact,self.dock,GREEN,q)
            self.canvas.yview_moveto(0)
        self.render_sidebar()
        # Favorites can change while the keypad overlay is open. Refresh its
        # ranking without invalidating the cached contacts or card pool.
        if getattr(self,'keypad_query_signature',None) is not None:
            self.update_keypad_results()

    def render_speed_rows(self,inner,items,expanded,toggle,parent,background,q='',limit=150):
        for w in inner.winfo_children(): w.destroy()
        fav=set(self.favorites())
        for i,c in enumerate(items[:limit]):
            rowbg=ROW if i%2==0 else ALT
            row=tk.Frame(inner,bg=rowbg,padx=8,pady=4,height=self.dock_row_height); row.pack(fill='x',pady=(0,self.dock_row_gap)); row.pack_propagate(False)
            info=tk.Frame(row,bg=rowbg,cursor='hand2')
            multi=len(c['phones'])>1; opened=c['id'] in expanded; prefix='' 
            top=tk.Label(info,text=self.dock_fit(prefix+(c.get('quick_name') or c['name']),self.dock_name_font,185),fg=WHITE,bg=rowbg,font=self.dock_name_font,anchor='w',bd=0,pady=0,highlightthickness=0,justify='left',cursor='hand2')
            if multi: top.configure(image=self.dock_arrows[opened],compound='left',text=' '+self.dock_fit(c.get('quick_name') or c['name'],self.dock_name_font,190))
            top.pack(fill='x')
            sub=tk.Label(info,text=self.dock_fit((f'{len(c["phones"])} numbers • expand' if multi else aligned_phone(c['phones'][0]) if c['phones'] else 'No phone number'),self.dock_phone_font,185),fg=MUTED,bg=rowbg,font=self.dock_phone_font,anchor='w',bd=0,pady=0,highlightthickness=0,justify='left',cursor='hand2')
            sub.pack(fill='x',pady=(1,0))
            for widget in (row,info,top,sub):
                widget.bind('<Button-3>',lambda e,c=c:self.speed_context(e,c,parent))
                if widget is not row: widget.bind('<Button-1>',lambda e,c=c:toggle(c) if len(c['phones'])>1 else self.call(c,parent))
            member=bool(fav.intersection(c.get('member_ids',(c['id'],))))
            action=self.dock_action_button(row,rowbg,c,member)
            if not multi and c['phones'] and dialable(c['phones'][0]):
                self.speed_call_button(row,rowbg,c,parent).pack(side='right',padx=(1,0))
            action.pack(side='right',padx=(4,0))
            info.pack(side='left',fill='both',expand=True)
            self.bind_dock_row_hover(row,info,top,sub,action,rowbg,member)
            if multi and opened:
                for line in c['lines']:
                    number=line['number']; label=' / '.join(line['labels']) or 'Phone'
                    line_row=tk.Frame(inner,bg=rowbg); line_row.pack(fill='x',pady=(0,2))
                    target=dict(c,phones=[number])
                    b=self.flat_button(line_row,'    '+label+'  •  '+format_phone(number),lambda t=target:self.call(t,parent),bg=rowbg,hover=ROW_HOVER,size=11,anchor='w',padx=7,pady=5)
                    if dialable(number): self.speed_call_button(line_row,rowbg,target,parent,True).pack(side='right')
                    b.pack(side='left',fill='x',expand=True)
                    for widget in (line_row,b): widget.bind('<Button-3>',lambda e,t=target:self.speed_context(e,t,parent,True))
        if not items:
            tk.Label(inner,text='No matching contacts' if q else 'Add favorites from your contacts' if parent==self.root else 'Search contacts to add Speed Dial',bg=background,fg=MUTED,font=(FONT,10,'bold')).pack(pady=14)
        if len(items)>limit:
            tk.Label(inner,text='Refine your search to see more results',bg=background,fg=MUTED,font=(FONT,10,'bold')).pack(pady=5)


    def toggle_dock_contact(self,c):
        cid=c['id']; pos=self.canvas.yview()[0]
        if cid in self.expanded_dock_contacts: self.expanded_dock_contacts.remove(cid)
        else: self.expanded_dock_contacts.add(cid)
        self.render_dock(); self.root.after_idle(lambda:self.canvas.yview_moveto(pos) if not self.closing else None)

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
        arrow='▼' if self.expanded else '▶'
        label=self.alias+' | Speed Dial'
        self.toggle_button.configure(text=f'{arrow}   {label}')
        self.dock_title_button.configure(text='Speed Dial  ▾')
        if self.dock_hidden or self.dock_suppressed:return
        def anchor():
            if self.closing or self.dock_hidden or self.dock_suppressed or generation!=self.dock_layout_generation:return
            # Work area excludes the Windows taskbar. Use explicit bottom-right
            # coordinates for both sizes; stale callbacks cannot move the dock.
            if os.name=='nt':
                from ctypes import wintypes
                rect=wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(rect),0):
                    left,top,right,bottom=rect.left,rect.top,rect.right,rect.bottom
                else: left,top=0,0; right,bottom=self.workarea()
            else: left,top=0,0; right,bottom=self.workarea()
            width=min(370,right-left); height=min(max(1,self.dock_body.winfo_reqheight()),bottom-top)
            x=max(left,right-width-8); y=max(top,bottom-height-8)
            geometry=f'{width}x{height}+{x}+{y}'
            if self.dock.geometry()!=geometry: self.dock.geometry(geometry)
        self.dock_layout_jobs=[self.root.after_idle(anchor),self.root.after(80,anchor),self.root.after(220,anchor)]

    def toggle_dock(self):
        if self.dock_hidden or self.dock_suppressed:return
        if self.expanded: self.collapse(); return
        self.expanded=True; self.layout_dock(); self.dock.focus_force(); self.dock_entry.focus_set()

    def collapse(self):
        if self.expanded:
            self.expanded=False; self.expanded_dock_contacts.clear(); self.dock_query.set(self.HINT)
        self.layout_dock()

    def hide_dock(self):
        self.collapse(); self.dock_hidden=True; self.dock.withdraw()

    def unhide_dock(self):
        if not self.dock_hidden:return
        self.dock_hidden=False; self.update_dock_visibility()
        if not self.dock_suppressed: self.dock.deiconify(); self.layout_dock()

    def show(self):
        self.collapse(); self.main_hidden=False; self.root.deiconify(); self.root.lift(); self.root.focus_force()

    def restore_existing_instance(self):
        """Handle a second EXE launch without rebuilding or resetting the UI."""
        if self.closing:return
        self.main_hidden=False
        if self.root.state() in ('iconic','withdrawn'):
            self.root.deiconify()
        # Keep any active dialog and its text/grab intact.
        grab=self.root.grab_current()
        target=grab.winfo_toplevel() if grab is not None else self.root
        target.lift(); target.focus_force()
        self.unhide_dock()
        self.update_dock_visibility()

    def close_main(self):
        if self.root.state()=='iconic': self.exit(); return
        self.collapse(); self.main_hidden=True; self.root.iconify()

    def on_unmap(self,e):
        if e.widget is not self.root or self.closing:return
        self.hide_keypad_results(); self.clear_hover()
        if self.root.state()=='iconic': self.main_hidden=True

    def configure_native_transitions(self):
        # Avoid DWM animating partially painted Tk child HWNDs. This setting
        # affects only the manager HWND, never Windows-wide animation settings.
        if os.name!='nt': return
        try:
            from ctypes import wintypes
            u=ctypes.windll.user32
            u.GetAncestor.argtypes=(wintypes.HWND,wintypes.UINT); u.GetAncestor.restype=wintypes.HWND
            hwnd=u.GetAncestor(self.root.winfo_id(),2)
            if not hwnd or hwnd==self.native_transition_hwnd: return
            self.native_transition_hwnd=hwnd
            set_attr=ctypes.windll.dwmapi.DwmSetWindowAttribute
            set_attr.argtypes=(wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD); set_attr.restype=ctypes.c_long
            enabled=wintypes.BOOL(1)
            result=set_attr(hwnd,3,ctypes.byref(enabled),ctypes.sizeof(enabled))
            self.native_transition_disabled=(result==0)
            if result!=0: self.record_error('Window rendering',f'Windows transition workaround unavailable (HRESULT {result & 0xffffffff:#010x})')
        except (OSError,AttributeError,tk.TclError) as exc:
            self.record_error('Window rendering',str(exc))

    def on_map(self,e):
        if e.widget is not self.root or self.closing:return
        # Restoring the taskbar entry now restores BOTH windows. Never
        # re-minimize root after mapping: that caused the visible flash.
        self.configure_native_transitions()
        self.main_hidden=False; self.unhide_dock()
        self.update_dock_visibility()

    def on_focus(self,e):
        if e.widget is self.root:
            if self.dock_hidden and self.root.state()=='normal': self.unhide_dock()
            self.update_dock_visibility()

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
        last=last_sync(self.cfg)
        if last is not None: self.last_success=last
        if changed or not self.tabs_inner.winfo_children():
            self.apply_preferences()
            if profile_changed or not self.tabs_inner.winfo_children(): self.render_tabs()
        else:
            self.update_info()

    def update_info(self):
        labels={'microsoft':'Outlook','microsoft_csv':'Microsoft CSV','phone':'Phone','google':'Google','demo':'Demo'}
        counts={k:sum(c.get('source')==k for c in getattr(self,'unmerged_contacts',[])) for k in labels}
        self.info.configure(text='   •   '.join([f'Total: {len(self.contacts):,} people' if len(self.contacts)!=len(getattr(self,'unmerged_contacts',self.contacts)) else f'Total: {len(self.contacts):,}',*[f'{labels[k]}: {v:,}' for k,v in counts.items() if v]]))
        stamp=self.last_success.strftime('%b %d, %Y  %I:%M %p').replace('  0','  ') if self.last_success else 'Not yet synced'
        diagnostics={(kind,detail) for kind,detail in (
            ('Configuration',self.config_error),('Configuration',self.cfg.get('_configuration_notice','')),
            ('Contact import',self.source_detail)) if detail}
        for category,detail in sorted(diagnostics-self.active_diagnostics): self.record_error(category,detail)
        self.active_diagnostics=diagnostics
        self.status.set('Last Sync: '+stamp)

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
            self.last_success=None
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
            state,data=self.messages.get_nowait()
            if state=='call_error': self.alert('Call',data,parent=self.root)
            else:
                self.busy=False
                if state=='ok':
                    self.sync_detail=''; self.reload_sources(data)
                else:
                    self.sync_detail='Sync failed; use Connect if sign-in is required • '+data
                    self.record_error('Outlook sync',self.sync_detail); self.update_info()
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
