"""Tabbed settings dialog. Draft changes are committed only by Apply or Save."""
import tkinter as tk
from tkinter import ttk, messagebox
import table_appearance as ta
import chip_analysis as ca

TABS=('Connection','Units & formats','Table appearance','Graphs & layout','Alerts','System tray','About')

class SettingsWindow:
    def __init__(self,app,w,m,tab=None):
        self.app=app;self.w=w;self.m=m;self.vars={};self.groups={};self.fields={};self.unit=app.prefs['temp'];self.ip=tk.StringVar(value=app.ip.get());self.token=tk.StringVar(value=app.token.get());self.grace=tk.StringVar(value=str(app.prefs.get('startup_grace_s',180)))
        self.defaults={'temp':'C','uptime':'seconds','clock':'24','share_display':m.SHARE_DISPLAY_OPTIONS[0],'minimize_tray':True,'close_tray':False,'auto_connect':True,**ta.DEFAULTS,**ca.DEFAULTS}
        w.geometry('840x650');w.minsize(680,410)
        outer=ttk.Frame(w,padding=12);outer.pack(fill='both',expand=True)
        self.tabs=ttk.Notebook(outer);self.tabs.pack(fill='both',expand=True)
        self.pages={}
        for title in TABS:
            page=ttk.Frame(self.tabs,padding=14);self.tabs.add(page,text=title);self.pages[title]=page;self.groups[title]=[];page.columnconfigure(1,weight=1)
        f=self.pages['Connection'];self.entry(f,0,'Miner IP address',self.ip);self.entry(f,1,'API token (optional)',self.token,show='*');self.check(f,2,'auto_connect','Auto-connect on launch','Connection')
        self.note(f,3,'Uses the last successfully connected address. First connection is manual.\nToken stays in memory only. Reconnect after changing address or token.')
        f=self.pages['Units & formats']
        for i,(k,label,options) in enumerate([('temp','Temperature units',('C','F')),('uptime','Uptime format',('seconds','hours/minutes/seconds')),('clock','Time format',('24','12')),('share_display','Best-share display',m.SHARE_DISPLAY_OPTIONS)]):self.combo(f,i,k,label,options,'Units & formats')
        self.note(f,4,'Temperature history and CSV remain stored in Celsius. Best-share formatting does not change saved measurements.')
        f=self.pages['Table appearance'];self.combo(f,0,'table_density','Table density',tuple(ta.DENSITIES),'Table appearance')
        for i,(k,label) in enumerate([('table_stripes','Alternating row colors'),('table_dividers','Column header dividing lines'),('table_hover','Highlight row under mouse'),('table_diagnostics','Color-coded diagnostic values'),('table_widths','Remember column widths'),('table_tooltips','Show tooltips for truncated text')],1):self.check(f,i,k,label,'Table appearance')
        ttk.Label(f,text='Live table preview',foreground=m.ACC).grid(row=7,column=0,columnspan=2,sticky='w',pady=(10,2))
        self.preview=ttk.Frame(f);self.preview.grid(row=8,column=0,columnspan=2,sticky='ew');self.preview.columnconfigure((0,1,2),weight=1)
        for k in self.groups['Table appearance']:self.vars[k].trace_add('write',lambda *_:self.draw_preview())
        self.draw_preview()
        self.note(f,9,'Diagnostic colors use row highlighting in native tables. Column separators are shown in headers. Apply to update the open program.')
        f=self.pages['Graphs & layout'];self.combo(f,0,'tuning_rows','Fixed tuning table rows',('1','2','3','4','5'),'Graphs & layout');self.combo(f,1,'tuning_period','Default tuning history period',tuple(ca.PERIODS),'Graphs & layout')
        for i,(k,label) in enumerate([('chip_summary','Show chip performance summary'),('chip_peers','Show matched board-peer comparison'),('tuning_exclude_startup','Exclude known startup samples from tuning comparisons'),('chip_adjust_graphs','Allow dragging divider between chip graphs'),('chip_remember_layout','Remember chip panel layout')],2):self.check(f,i,k,label,'Graphs & layout')
        self.note(f,7,'Table height is fixed until you change this setting or manually collapse it. Graphs never shift when rows arrive. Drag the chart divider to change graph heights. Startup exclusion affects tuning summaries only; all raw history remains recorded.')
        # Scrollable alert panel to support smaller displays.
        f=self.pages['Alerts'];f.rowconfigure(0,weight=1);f.columnconfigure(0,weight=1)
        canvas=tk.Canvas(f,bg=m.BG,highlightthickness=0);canvas._window_drag_background=True;canvas.grid(row=0,column=0,sticky='nsew');scroll=ttk.Scrollbar(f,orient='vertical',command=canvas.yview);scroll.grid(row=0,column=1,sticky='ns');canvas.configure(yscrollcommand=scroll.set)
        inner=ttk.Frame(canvas);win=canvas.create_window(0,0,window=inner,anchor='nw');inner.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')));canvas.bind('<Configure>',lambda e:canvas.itemconfigure(win,width=e.width));inner.columnconfigure(1,weight=1)
        self.entry(inner,0,'Startup HW alert grace (seconds)',self.grace,width=12);self.note(inner,1,'0–900 seconds. Only chip HW warnings are suppressed; thermal alerts remain active. Blank thresholds disable individual alerts.')
        self.rules=m.ALERT_RULES+[(a+'_chip_'+p,a.upper()+' chip HW '+p,None,'max','%') for a in ('btc','ltc') for p in ('1m','5m','60m')]
        self.vrm_unit=tk.StringVar(value='°'+self.unit)
        for i,(key,label,_,direction,unit) in enumerate(self.rules,2):
            value=app.limits.get(key)
            if key=='vrm':value=m.display_temp(value,self.unit)
            v=tk.StringVar(value='' if value is None else f'{value:.15g}');self.fields[key]=v
            self.entry(inner,i,label,v,width=12);ttk.Label(inner,textvariable=self.vrm_unit if key=='vrm' else None,text='' if key=='vrm' else unit).grid(row=i,column=2,sticky='w',padx=5)
        def wheel(e):
            if self.tabs.tab(self.tabs.select(),'text')!='Alerts':return
            target=w.winfo_containing(w.winfo_pointerx(),w.winfo_pointery())
            while target is not None:
                if target in (canvas,inner):
                    delta=getattr(e,'delta',0);canvas.yview_scroll(-1 if delta>0 or getattr(e,'num',0)==4 else 1,'units');return 'break'
                target=getattr(target,'master',None)
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'):w.bind(event,wheel,add='+')
        f=self.pages['System tray'];self.check(f,0,'minimize_tray','Minimize to notification area (tray)','System tray');self.check(f,1,'close_tray','Close to notification area (tray)','System tray');self.note(f,2,'Monitoring, history and firmware logs continue while hidden in the system tray.')
        f=self.pages['About'];ttk.Label(f,text='Harlo H15 Monitor',font=('Segoe UI',20,'bold'),foreground=m.ACC).grid(row=0,column=0,columnspan=2,sticky='w');self.note(f,1,'Beta '+m.VERSION+'\nDeveloped by: Neolain\n\nRead-only monitoring and diagnostic software for Harlo H15.\nTelemetry and unredacted firmware logs stay on your computer. No miner settings are changed.')
        buttons=ttk.Frame(outer);buttons.pack(fill='x',pady=(10,0));ttk.Button(buttons,text='Restore tab defaults',command=self.reset).pack(side='left');ttk.Button(buttons,text='Cancel',command=w.destroy).pack(side='right');ttk.Button(buttons,text='Save',style='Accent.TButton',command=lambda:self.apply(True)).pack(side='right',padx=5);ttk.Button(buttons,text='Apply',command=self.apply).pack(side='right')
        self.select(tab or app.prefs.get('settings_tab','Connection'));self.tabs.bind('<<NotebookTabChanged>>',self.remember,add='+')
    def select(self,name):self.tabs.select(self.pages.get(name,self.pages['Connection']))
    def remember(self,e=None):
        self.app.prefs['settings_tab']=self.tabs.tab(self.tabs.select(),'text');self.app.save_settings()
    def entry(self,f,i,label,var,**kw):
        ttk.Label(f,text=label).grid(row=i,column=0,sticky='w',pady=4);ttk.Entry(f,textvariable=var,**kw).grid(row=i,column=1,sticky='ew',padx=(14,0),pady=3)
    def note(self,f,i,text):ttk.Label(f,text=text,foreground=self.m.MUTED,wraplength=590,justify='left').grid(row=i,column=0,columnspan=3,sticky='w',pady=8)
    def combo(self,f,i,k,label,options,group):
        v=tk.StringVar(value=self.app.prefs[k]);self.vars[k]=v;self.groups[group].append(k);ttk.Label(f,text=label).grid(row=i,column=0,sticky='w',pady=5);ttk.Combobox(f,textvariable=v,values=options,state='readonly',width=28).grid(row=i,column=1,sticky='ew',padx=(14,0))
    def check(self,f,i,k,label,group):
        v=tk.BooleanVar(value=self.app.prefs[k]);self.vars[k]=v;self.groups[group].append(k);ttk.Checkbutton(f,text=label,variable=v).grid(row=i,column=0,columnspan=2,sticky='w',pady=3)
    def draw_preview(self):
        for child in self.preview.winfo_children():child.destroy()
        p={k:self.vars[k].get() for k in self.groups['Table appearance']};size,_,pad=ta.DENSITIES.get(p['table_density'],ta.DENSITIES['Comfortable'])
        for i,row in enumerate([('Chip','Hashrate','HW errors'),('BTC #0','4.478 TH/s','6.7%'),('BTC #1','4.492 TH/s','4.8%'),('BTC #2','4.599 TH/s','3.0%')]):
            for j,v in enumerate(row):
                bg='#304537' if i==0 else '#202d24' if i%2==0 and p['table_stripes'] else '#151e18';fg='#c5e6ae' if i==0 else '#f2d18b' if p['table_diagnostics'] and i else '#e3ecdf'
                tk.Label(self.preview,text=v,bg=bg,fg=fg,font=('Segoe UI',size,'bold' if i==0 else 'normal'),anchor='w' if j==0 else 'e',padx=7,pady=pad).grid(row=i,column=j,sticky='ew',padx=1 if i==0 and p['table_dividers'] else 0)
    def reset(self):
        group=self.tabs.tab(self.tabs.select(),'text')
        for k in self.groups[group]:self.vars[k].set(self.defaults[k])
        if group=='Connection':self.ip.set(self.m.ADDRESS_PLACEHOLDER);self.token.set('')
        if group=='Alerts':
            self.grace.set('180')
            for k,v in self.fields.items():v.set(f'{self.m.display_temp(90,self.unit):g}' if k=='vrm' else '')
    def apply(self,close=False):
        a=self.app;m=self.m
        try:g=int(self.grace.get());assert 0<=g<=900
        except (ValueError,AssertionError):self.select('Alerts');messagebox.showerror('Startup grace','Enter 0–900 seconds.',parent=self.w);return
        address=self.ip.get().strip()
        if address and address.casefold()!=m.ADDRESS_PLACEHOLDER and m.saved_address(address)==m.ADDRESS_PLACEHOLDER:
            self.select('Connection');messagebox.showerror('Address','Enter a valid IP or HTTP(S) address.',parent=self.w);return
        limits={}
        for key,v in self.fields.items():
            raw=v.get().strip();n=m.num(raw)
            if raw and (n is None or (key!='vrm' and n<0) or ('_chip_' in key and n>100)):
                self.select('Alerts');messagebox.showerror('Invalid threshold','Enter a valid number or leave blank.',parent=self.w);return
            if key=='vrm' and n is not None and self.unit=='F':n=(n-32)*5/9
            limits[key]=n
        for prefix in ('fan1','fan2','btc','ltc'):
            low=limits[prefix+'_min'];high=limits[prefix+'_max']
            if low is not None and high is not None and low>=high:self.select('Alerts');messagebox.showerror('Invalid thresholds','Minimum must be below maximum.',parent=self.w);return
        a.prefs.update({k:v.get() for k,v in self.vars.items()});a.prefs['startup_grace_s']=g;a.ip.set(m.saved_address(address));a.token.set(self.token.get().strip())
        if a.limits!=limits:a.active_alerts.clear()
        a.limits=limits;a.alert.set('' if limits['vrm'] is None else str(limits['vrm']))
        self.unit=a.prefs['temp'];self.vrm_unit.set('°'+self.unit);v=m.display_temp(limits['vrm'],self.unit);self.fields['vrm'].set('' if v is None else f'{v:.15g}')
        a.apply_appearance();a.render_live();a.refresh_share_summary();a.update_history_table();a.draw();a.chip_history.apply_layout();a.chip_history.refresh()
        if a.last:a.status.set(('Online' if a.last['status']=='online' else a.last['status'].upper())+' • '+m.display_time(a.last['time'],a.prefs['clock'])+(' • '+a.last['error'][:65] if a.last.get('error') else ''))
        self.remember()
        if close:self.w.destroy()
