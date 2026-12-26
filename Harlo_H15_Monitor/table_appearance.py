"""Shared, local presentation preferences for telemetry tables."""
import tkinter as tk
from tkinter import ttk, font as tkfont

DEFAULTS={'table_density':'Comfortable','table_stripes':True,'table_dividers':True,'table_hover':True,'table_diagnostics':True,'table_widths':True,'table_tooltips':True}
DENSITIES={'Compact':(9,24,1),'Comfortable':(11,32,3),'Large':(13,40,5)}
COLORS={'Severe':'#ff9292','High':'#ffb18a','Elevated':'#f2d18b','Low rate':'#f2d18b','Normal':'#b9e3a3','Low':'#b9e3a3'}
TEXT_COLUMNS={'time','start','end','algorithm','health','health_basis','rate_status','rate_kind','mode','note','status','log_stamp','btc_pool_hosts','ltc_pool_hosts','message'}

def config(prefs):
    p={k:prefs.get(k,v) for k,v in DEFAULTS.items()}
    if p['table_density'] not in DENSITIES:p['table_density']='Comfortable'
    for k in DEFAULTS:
        if isinstance(DEFAULTS[k],bool) and not isinstance(p[k],bool):p[k]=DEFAULTS[k]
    return p

def style(root,prefs):
    p=config(prefs);size,height,pad=DENSITIES[p['table_density']];s=ttk.Style(root)
    # Row height follows Tk's font scaling, with a minimum for the chosen density.
    height=max(height,tkfont.Font(root=root,family='Segoe UI',size=size).metrics('linespace')+2*pad+4)
    s.configure('Treeview',font=('Segoe UI',size),rowheight=height)
    s.configure('Treeview.Heading',font=('Segoe UI',size,'bold'),background='#304537',foreground='#c5e6ae',relief='solid' if p['table_dividers'] else 'flat',borderwidth=1 if p['table_dividers'] else 0,bordercolor='#405448',padding=(7,pad+3))
    for i,bg in enumerate(('#151e18','#202d24' if p['table_stripes'] else '#151e18','#34483a')):
        s.configure(f'Table{i}.TFrame',background=bg)
        s.configure(f'Table{i}.TLabel',background=bg,foreground='#e3ecdf',font=('Segoe UI',size),padding=(5,pad))
        s.configure(f'Table{i}Value.TLabel',background=bg,foreground='#e3ecdf',font=('Segoe UI',size,'bold'),padding=(5,pad))

class Appearance:
    def __init__(self,tree,name=None,prefs=None,widths=None):
        self.tree=tree;self.name=name;self.prefs=prefs if prefs is not None else {};self.widths=widths if widths is not None else {};self.hover=None;self.tip=None;self.timer=None;self.drag=False;self.cell=None
        for event,fn in [('<Motion>',self.motion),('<Leave>',self.leave),('<ButtonPress-1>',self.press),('<ButtonRelease-1>',self.release),('<Destroy>',self.destroy)]:tree.bind(event,fn,add='+')
        self.refresh()
    def options(self):return config(self.prefs)
    def apply_columns(self):
        t=self.tree;p=self.options();saved=self.widths.get(self.name,{}) if self.name else {}
        if not isinstance(saved,dict):saved={}
        f=tkfont.Font(root=t,family='Segoe UI',size=DENSITIES[p['table_density']][0],weight='bold')
        for col in t['columns']:
            width=max(int(t.column(col,'width')),f.measure(t.heading(col,'text'))+26)
            v=saved.get(col)
            if p['table_widths'] and isinstance(v,int) and 40<=v<=4000:width=v
            t.column(col,width=width,anchor='w' if col in TEXT_COLUMNS or col.endswith('_hosts') else 'e')
    def refresh(self):
        t=self.tree;p=self.options()
        for i in range(2):t.tag_configure(f'__stripe{i}',background='#202d24' if i and p['table_stripes'] else '#151e18')
        t.tag_configure('__hover',background='#34483a')
        for tag,c in COLORS.items():t.tag_configure(tag,foreground=c if p['table_diagnostics'] else '#e3ecdf')
        self.restripe()
    def tag_row(self,iid,i):
        t=self.tree
        if not iid or not t.exists(iid):return
        tags=tuple(x for x in t.item(iid,'tags') if not x.startswith('__'))
        tags+=(('__hover' if self.options()['table_hover'] and iid==self.hover else f'__stripe{i%2}'),)
        if tuple(t.item(iid,'tags'))!=tags:t.item(iid,tags=tags)
    def restripe(self):
        for i,iid in enumerate(self.tree.get_children()):self.tag_row(iid,i)
    def set_hover(self,row):
        previous=self.hover;self.hover=row
        for iid in (previous,row):
            if iid and self.tree.exists(iid):self.tag_row(iid,self.tree.index(iid))
    def press(self,e):
        self.drag=self.tree.identify_region(e.x,e.y)=='separator';self.hide_tip()
    def release(self,e):
        if self.drag and self.name and self.options()['table_widths']:
            if not isinstance(self.widths.get(self.name),dict):self.widths[self.name]={}
            self.widths[self.name].update({c:int(self.tree.column(c,'width')) for c in self.tree['columns']})
        self.drag=False
    def motion(self,e):
        t=self.tree;row=t.identify_row(e.y);col=t.identify_column(e.x);cell=(row,col)
        if row!=self.hover:self.set_hover(row)
        if cell==self.cell:return
        self.hide_tip();self.cell=cell
        if row and col and self.options()['table_tooltips']:
            self.timer=t.after(550,lambda:self.show_tip(row,col))
    def show_tip(self,row,col):
        self.timer=None;t=self.tree
        if not t.exists(row) or not self.options()['table_tooltips']:return
        b=t.bbox(row,col)
        if not b:return
        try:value=t.set(row,t['columns'][int(col[1:])-1])
        except (IndexError,ValueError,tk.TclError):return
        f=tkfont.Font(root=t,family='Segoe UI',size=DENSITIES[self.options()['table_density']][0])
        if f.measure(value)+12<=b[2]:return
        self.tip=tk.Toplevel(t);self.tip.wm_overrideredirect(True);self.tip.wm_geometry(f'+{t.winfo_pointerx()+12}+{t.winfo_pointery()+16}')
        tk.Label(self.tip,text=value,bg='#304537',fg='#f0f5ed',justify='left',wraplength=650,padx=8,pady=5).pack()
    def hide_tip(self):
        if self.timer is not None:self.tree.after_cancel(self.timer);self.timer=None
        if self.tip is not None:self.tip.destroy();self.tip=None
    def leave(self,e=None):
        self.hide_tip();self.cell=None;self.set_hover(None)
    def destroy(self,e):
        if e.widget==self.tree:self.hide_tip()
