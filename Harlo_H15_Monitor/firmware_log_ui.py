"""Firmware log viewer; archive writes happen in the existing polling thread."""
import csv, tkinter as tk
from tkinter import ttk, filedialog, messagebox
import firmware_log as fw
import table_appearance as ta

class LogWindow:
    def __init__(self,app,w,m):
        self.app=app;self.w=w;self.m=m;self.previous=None
        w.geometry('980x610');w.minsize(660,330)
        f=ttk.Frame(w,padding=10);f.pack(fill='both',expand=True)
        bar=ttk.Frame(f);bar.pack(fill='x');self.kind=tk.StringVar(value='All');self.search=tk.StringVar();self.follow=tk.BooleanVar(value=True)
        ttk.Label(bar,text='Category').pack(side='left');cb=ttk.Combobox(bar,textvariable=self.kind,values=('All','Startup / boards','Recovery','Voltage transition','Power / voltage','Warning / error','Telemetry','Observed event','Other'),state='readonly',width=20);cb.pack(side='left',padx=5);cb.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        ttk.Label(bar,text='Search').pack(side='left');en=ttk.Entry(bar,textvariable=self.search,width=24);en.pack(side='left',padx=5);en.bind('<Return>',lambda e:self.refresh());ttk.Button(bar,text='Filter / refresh',command=self.refresh).pack(side='left');ttk.Checkbutton(bar,text='Auto-scroll',variable=self.follow,command=self.refresh).pack(side='left',padx=6)
        ttk.Button(bar,text='Export filtered CSV',command=self.export).pack(side='right')
        self.info=tk.StringVar();ttk.Label(f,textvariable=self.info,foreground=m.MUTED,wraplength=850).pack(anchor='w',pady=6)
        body=ttk.Frame(f);body.pack(fill='both',expand=True);body.rowconfigure(0,weight=1);body.columnconfigure(0,weight=1)
        self.text=tk.Text(body,bg=m.GRAPH_BG,fg=m.FG,insertbackground=m.FG,wrap='none',font=('Consolas',10),state='disabled');self.text.grid(row=0,column=0,sticky='nsew')
        ys=ttk.Scrollbar(body,orient='vertical',command=self.text.yview);ys.grid(row=0,column=1,sticky='ns');xs=ttk.Scrollbar(body,orient='horizontal',command=self.text.xview);xs.grid(row=1,column=0,sticky='ew');self.text.configure(yscrollcommand=ys.set,xscrollcommand=xs.set)
        for k,color in [('Startup / boards',m.ACC),('Observed event',m.ACC),('Recovery',m.TEAL),('Voltage transition','#b99bea'),('Power / voltage','#79c8ed'),('Warning / error',m.WARN)]:self.text.tag_configure(k,foreground=color)
        ttk.Label(f,text='Latest 1,500 matching lines on screen; export includes all matches. PC observation time precedes original firmware message.\nNew firmware messages are saved verbatim, including private fields; review before sharing. Older redacted entries may remain. Unobserved / overwritten log entries cannot be recovered.',foreground=m.MUTED,wraplength=900).pack(anchor='w',pady=5)
        self.apply_appearance()
    def apply_appearance(self):
        p=ta.config(self.app.prefs);size,_,pad=ta.DENSITIES[p['table_density']];self.text.configure(font=('Consolas',size),spacing1=pad,spacing3=pad)
        for k,color in [('Startup / boards',self.m.ACC),('Observed event',self.m.ACC),('Recovery',self.m.TEAL),('Voltage transition','#b99bea'),('Power / voltage','#79c8ed'),('Warning / error',self.m.WARN)]:self.text.tag_configure(k,foreground=color if p['table_diagnostics'] else self.m.FG)
        self.text.tag_configure('stripe0',background='#151e18');self.text.tag_configure('stripe1',background='#202d24' if p['table_stripes'] else '#151e18');self.refresh()
    def host(self):return self.app.host or self.m.base_url(self.app.ip.get())
    def refresh(self):
        if not self.w.winfo_exists():return
        try:
            db=self.m.database()
            try:rows=fw.query(db,self.host(),self.kind.get(),self.search.get().strip())
            finally:db.close()
            last=self.app.last or {}
            status=last.get('log_archive_status') or 'Not yet polled / disconnected'
            success=last.get('log_last_success');attempt=last.get('log_last_attempt')
            def shown(stamp):return self.m.display_time(stamp,self.app.prefs['clock'],date=True) if stamp else '—'
            detail=f'{len(rows):,} matching archived lines displayed • current log polling: {status}'
            detail+=f"\nLast successful retrieval: {shown(success)}  |  Last attempt: {shown(attempt)}"
            detail+=f"\nSuccessful requests: {last.get('log_poll_total_successes',0)}  |  Failed requests: {last.get('log_poll_total_failures',0)}  |  Consecutive failures: {last.get('log_poll_failures',0)}"
            if last.get('log_poll_error'):detail+='\nLast request error: '+last['log_poll_error']
            self.info.set(detail)
            key=(self.app.prefs['clock'],rows)
            if key==self.previous:
                if self.follow.get():self.text.see('end')
                return
            old=self.text.yview();xold=self.text.xview();prior=self.previous;self.previous=key
            # Anchor to the same retained log message rather than a changing fraction.
            old_rows=prior[1] if prior else [];positions={tuple(row):i+1 for i,row in enumerate(rows)}
            def translated(index):
                line,col=map(int,str(index).split('.'))
                if 0<line<=len(old_rows):
                    dest=positions.get(tuple(old_rows[line-1]))
                    if dest is not None:return f'{dest}.{col}'
                return None
            anchor=translated(self.text.index('@0,0'));selected=self.text.tag_ranges('sel');selection=None
            if len(selected)==2 and prior and prior[0]==key[0]:
                start,end=(translated(i) for i in selected)
                if start and end and tuple(map(int,start.split('.')))<=tuple(map(int,end.split('.'))):selection=(start,end)
            self.text.configure(state='normal');self.text.delete('1.0','end')
            for i,(stamp,boot,kind,line) in enumerate(rows):self.text.insert('end',f'{self.m.display_time(stamp,self.app.prefs["clock"],date=True)} | boot {boot} | {line}\n',(kind,f'stripe{i%2}'))
            self.text.configure(state='disabled')
            if self.follow.get():self.text.see('end')
            elif anchor:self.text.yview(anchor)
            else:self.text.yview_moveto(old[0])
            self.text.xview_moveto(xold[0])
            if selection:self.text.tag_add('sel',*selection)
        except Exception as e:self.info.set('Archive unavailable: '+str(e))
    def export(self):
        path=filedialog.asksaveasfilename(parent=self.w,defaultextension='.csv',initialfile='h15_firmware_logs.csv',filetypes=[('CSV','*.csv')])
        if not path:return
        try:
            db=self.m.database()
            try:rows=fw.query(db,self.host(),self.kind.get(),self.search.get().strip(),None)
            finally:db.close()
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f);writer.writerow(['observed_pc_time','observed_boot','category','firmware_message']);writer.writerows(rows)
        except Exception as e:messagebox.showerror('Export',str(e),parent=self.w)
