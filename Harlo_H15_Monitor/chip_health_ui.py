"""Selected-chip history and observed tuning comparisons."""
import tkinter as tk
from tkinter import ttk, simpledialog
from datetime import datetime,timezone,timedelta
from bisect import bisect_left
import time, math, json
import chip_health as health
import chip_analysis as ca
import firmware_log as fw
from chart_legend import draw_legend, legend_index
from tkinter import font as tkfont

class ChipHistory:
    def __init__(self,app,parent,m):
        self.app=app;self.parent=parent;self.m=m;self.points=[];self.keys={};self.last_refresh=0;self.hover=None;self.hidden=set();self.legend_bounds={};self.transforms={}
        self.end_labels=tk.BooleanVar(value=False);self.selection=tk.StringVar();self.period=tk.StringVar(value='1 hour');self.info=tk.StringVar(value='Connect or refresh to view saved chip samples.');self.readout=tk.StringVar()
        bar=ttk.Frame(parent);bar.pack(fill='x');ttk.Label(bar,text='Chip').pack(side='left');self.combo=ttk.Combobox(bar,state='readonly',textvariable=self.selection,width=28);self.combo.pack(side='left',padx=4);ttk.Label(bar,text='Period').pack(side='left');period=ttk.Combobox(bar,state='readonly',textvariable=self.period,values=['15 minutes','1 hour','6 hours','24 hours','7 days'],width=13);period.pack(side='left',padx=4);ttk.Button(bar,text='Refresh',command=self.refresh).pack(side='left');ttk.Button(bar,text='Export all chip CSV',command=lambda:app.save_csv(True)).pack(side='right')
        ttk.Checkbutton(bar,text='Line-end labels',variable=self.end_labels,command=self.draw).pack(side='left',padx=6)
        self.combo.bind('<<ComboboxSelected>>',lambda e:self.refresh());period.bind('<<ComboboxSelected>>',lambda e:self.refresh());parent.bind('<Map>',lambda e:self.refresh() if e.widget==parent else None,add='+')
        ttk.Label(parent,textvariable=self.info,foreground=m.MUTED,wraplength=900).pack(anchor='w',pady=3)
        self.charts=[];self.states=[];self.baseline=None;self.selected_range=None;self.context=None;self._layout=None;self._graph_height=None
        prefs=ca.config(app.prefs);self.tuning_period=tk.StringVar(value=prefs['tuning_period']);self.summary_text=tk.StringVar(value='Chip performance: —');self.peer_text=tk.StringVar(value='Matched board peers: —');self.error_text=tk.StringVar(value='Peak HW: —');self.detail_text=tk.StringVar(value='Select a tuning period to compare or add a note.');self.summary_label=ttk.Label(parent,textvariable=self.summary_text,foreground=m.ACC);self.summary_label.pack(fill='x',pady=2);self.error_label=ttk.Label(parent,textvariable=self.error_text,foreground=m.MUTED);self.error_label.pack(fill='x',pady=2);self.peer_label=ttk.Label(parent,textvariable=self.peer_text,foreground=m.MUTED);self.peer_label.pack(fill='x',pady=2)
        self.graphs=tk.PanedWindow(parent,orient='vertical',height=1,width=1,bg=m.BORDER,bd=0,sashwidth=5,sashrelief='flat',showhandle=False);self.graphs.pack(fill='both',expand=True,pady=2)
        self.graphs.bind('<ButtonPress-1>',self.sash_press,add='+');self.graphs.bind('<ButtonRelease-1>',self.sash_release,add='+');self.graphs.bind('<Configure>',self.graph_resize,add='+')
        for title,series in [('Chip hashrate',[('rate_ghs','Chip hashrate',m.ACC)]),('Hardware error rates (%)',[('hw_pct_1m','1 min HW errors',m.TEAL),('hw_pct_5m','5 min HW errors','#e7b66a'),('hw_pct_60m','60 min HW errors','#d6a0e8')])]:
            c=tk.Canvas(self.graphs,bg=m.GRAPH_BG,highlightbackground=m.BORDER,highlightthickness=1,height=130);self.graphs.add(c,minsize=100,stretch='always');self.charts.append((c,title,series));c.bind('<Configure>',lambda e:self.draw());c.bind('<Motion>',lambda e,c=c:self.motion(c,e.x,e.y));c.bind('<Leave>',lambda e,c=c:(c.configure(cursor=''),self.clear_hover()));c.bind('<Button-1>',self.legend_click)
        parent.bind('<Unmap>',lambda e:self.clear_hover() if e.widget==parent else None,add='+')
        self.readout_label=ttk.Label(parent,textvariable=self.readout,foreground=m.MUTED);self.readout_label.pack(fill='x')
        self.controls=ttk.Frame(parent);self.controls.pack(fill='x',pady=(4,0));ttk.Label(self.controls,text='Tuning history',foreground=m.ACC).pack(side='left');period_box=ttk.Combobox(self.controls,state='readonly',textvariable=self.tuning_period,values=tuple(ca.PERIODS),width=12);period_box.pack(side='left',padx=4);period_box.bind('<<ComboboxSelected>>',lambda e:self.refresh());self.collapse_button=ttk.Button(self.controls,text='Collapse',command=self.toggle_table);self.collapse_button.pack(side='right');ttk.Button(self.controls,text='Note',command=self.add_note).pack(side='right',padx=2);ttk.Button(self.controls,text='Set baseline',command=self.set_baseline).pack(side='right',padx=2);ttk.Button(self.controls,text='Show period',command=self.show_period).pack(side='right',padx=2);ttk.Button(self.controls,text='Live range',command=self.live_range).pack(side='right',padx=2)
        cols=('start','end','frequency','voltage','mode','samples','rate','errors');self.table=m.ChipTable(parent,cols,'tuning',app.prefs,getattr(app,'column_widths',None));self.table.frame.pack_configure(fill='x',expand=False,pady=2);self.table.tree.configure(height=3);self.table.hscroll.grid(row=1,column=0,sticky='ew');self.table.tree.configure(xscrollcommand=self.table.hscroll.set)
        self.sort=None;self.desc=False;self.groups=[];self.notes={};self.row_data={}
        for k,l,w in zip(cols,['First observed','Last observed','MHz','Set mV','Mode','Samples','Avg hashrate','Avg 5m HW %'],[155,155,75,80,100,70,95,100]):self.table.tree.heading(k,text=l,command=lambda k=k:self.sort_by(k));self.table.tree.column(k,width=w,anchor='w')
        self.table.appearance.apply_columns();self.table.tree.bind('<<TreeviewSelect>>',lambda e:self.update_detail(),add='+');self.table.tree.bind('<Double-1>',self.double_click,add='+')
        self.detail_label=ttk.Label(parent,textvariable=self.detail_text,foreground=m.MUTED);self.detail_label.pack(fill='x');self.collapsed=prefs['chip_tuning_collapsed'] if prefs['chip_remember_layout'] else False;self.ratio=prefs['chip_graph_ratio'] if prefs['chip_remember_layout'] else .5;self.apply_layout()
        # Changing chip or graph period returns to the regular rolling range.
        self.combo.bind('<<ComboboxSelected>>',lambda e:self.live_range());period.bind('<<ComboboxSelected>>',lambda e:self.live_range())
    def apply_layout(self):
        p=ca.config(self.app.prefs);old=self._layout;self._layout=p
        self.table.tree.configure(height=int(p['tuning_rows']))
        # Reserve an explicit height from the requested native row metrics,
        # independent of scrollbar mapping and actual displayed row count.
        self.table.frame.grid_propagate(False)
        self.table.frame.configure(height=self.table.tree.winfo_reqheight()+self.table.hscroll.winfo_reqheight())
        for label,enabled in ((self.summary_label,p['chip_summary']),(self.error_label,p['chip_summary']),(self.peer_label,p['chip_peers'])):
            if enabled:label.pack(fill='x',pady=2,before=self.graphs)
            else:label.pack_forget()
        if old and old['tuning_period']!=p['tuning_period']:self.tuning_period.set(p['tuning_period'])
        if not p['chip_remember_layout']:self.ratio=.5
        self._graph_height=None
        self.update_collapse();self.graph_resize()
    def graph_resize(self,event=None):
        height=self.graphs.winfo_height()
        if height>210 and height!=self._graph_height:
            self._graph_height=height
            target=max(100,min(height-105,int((height-5)*self.ratio)))
            try:
                if abs(self.graphs.sash_coord(0)[1]-target)>1:self.graphs.sash_place(0,0,target)
            except tk.TclError:pass
    def sash_press(self,event):
        if self.graphs.identify(event.x,event.y) and not ca.config(self.app.prefs)['chip_adjust_graphs']:return 'break'
    def sash_release(self,event):
        if not ca.config(self.app.prefs)['chip_adjust_graphs']:return
        try:self.ratio=min(.8,max(.2,self.graphs.sash_coord(0)[1]/max(1,self.graphs.winfo_height()-5)))
        except tk.TclError:return
        if ca.config(self.app.prefs)['chip_remember_layout']:self.app.prefs['chip_graph_ratio']=self.ratio;self.persist()
    def persist(self):
        if hasattr(self.app,'save_settings'):self.app.save_settings()
    def update_collapse(self):
        if self.collapsed:self.table.frame.pack_forget();self.collapse_button.configure(text='Expand')
        else:self.table.frame.pack(fill='x',expand=False,pady=2,before=self.detail_label);self.collapse_button.configure(text='Collapse')
    def toggle_table(self):
        self.collapsed=not self.collapsed;self.update_collapse()
        if ca.config(self.app.prefs)['chip_remember_layout']:self.app.prefs['chip_tuning_collapsed']=self.collapsed;self.persist()
    def chosen(self):
        sel=self.table.tree.selection();return self.row_data.get(sel[0]) if sel else None
    def double_click(self,e):
        if self.table.tree.identify_region(e.x,e.y)=='cell':self.show_period()
    def show_period(self):
        r=self.chosen()
        if r:self.selected_range=(r['start'],r['end']);self.refresh()
    def live_range(self):
        self.selected_range=None;self.refresh()
    def set_baseline(self):
        r=self.chosen()
        if r:self.baseline=dict(r);self.update_detail()
    def add_note(self):
        r=self.chosen();key=self.keys.get(self.selection.get())
        if not r or not key or not self.context:return
        note=simpledialog.askstring('Experiment note','Note for this observed tuning period (blank removes):',initialvalue=self.notes.get(r['start'],''),parent=self.parent)
        if note is None:return
        db=self.m.database()
        try:ca.save_note(db,self.context[0],key,r['start'],note)
        finally:db.close()
        self.refresh()
    def update_detail(self):
        r=self.chosen();base=self.baseline
        if not r:self.detail_text.set('Select a tuning period • sample averages, not controlled benchmarks.');return
        text='Selected period: '+self.m.display_time(r['start'],self.app.prefs['clock'],date=True)
        if base:
            text+=' | Baseline: '+self.m.display_time(base['start'],self.app.prefs['clock'],date=True)
            if r['rate'] is not None and base['rate'] is not None and base['rate']>0:text+=f" | Rate {100*(r['rate']/base['rate']-1):+.1f}%"
            if r['errors'] is not None and base['errors'] is not None:text+=f" | HW {r['errors']-base['errors']:+.2f} pp"
        if r['start'] in self.notes:text+=' | Note: '+self.notes[r['start']].replace('\n',' ')
        self.detail_text.set(text)
    def update_summary(self,db,host,key):
        m=self.m;thresholds={p:getattr(self.app,'limits',{}).get(key[0].lower()+'_chip_'+p) for p in ('1m','5m','60m')};s=ca.summary(self.points,thresholds)
        rate=lambda x:m.fmt(health.display_rate(x,key[0]),digits=3)
        temp=lambda x:m.fmt(m.display_temp(x,self.app.prefs.get('temp','C')),unit='°'+self.app.prefs.get('temp','C'))
        self.summary_text.set(f"Rate avg/min/max: {rate(s['rate_mean'])} / {rate(s['rate_min'])} / {rate(s['rate_max'])} {self.rate_unit()}  |  Variation (CV): {m.fmt(s['cv'],'%')}  |  Avg 5m HW: {m.fmt(s['hw_mean'],'%',2)}  |  Temp avg/max: {temp(s['temp_mean'])} / {temp(s['temp_max'])}")
        peer=ca.peer_comparison(db,host,key,self.points) if ca.config(self.app.prefs)['chip_peers'] else None
        detail='Peak HW 1/5/60m: '+ ' / '.join(m.fmt(s['peak_'+p],'%',1) for p in ('1m','5m','60m'))+' | Above alert threshold: '+ ' / '.join(m.fmt(s['over_'+p],'%',1) for p in ('1m','5m','60m'))+' of samples'
        self.error_text.set(detail)
        detail='Matched board peers: unavailable'
        if peer:
            best=peer['best'];delta=peer['delta_pct'];detail=f"Matched peers: {rate(peer['selected'])} vs median {rate(peer['median'])} {self.rate_unit()} ({delta:+.1f}% relative)" if delta is not None else 'Matched peer median unavailable'
            detail+=f"; {peer['matched']}/{peer['eligible']} polls"
            if best:detail+=f"; best #{best[1][2]} {rate(best[0])}"
        self.peer_text.set(detail)
    def algorithm(self):
        key=self.keys.get(self.selection.get())
        if key:return key[0]
        return next((p.get('algorithm') for p in self.points if p.get('algorithm')),None)
    def rate_unit(self):
        return health.display_rate_unit(self.algorithm())
    def value(self,p,k):
        return health.display_rate(p.get(k),self.algorithm()) if k=='rate_ghs' else health.n(p.get(k))
    def series_label(self,k,label):
        return f'{label} ({self.rate_unit()})' if k=='rate_ghs' else label
    def sort_by(self,k):
        if self.sort!=k:self.sort=k;self.desc=False
        elif not self.desc:self.desc=True
        else:self.sort=None;self.desc=False
        self.render_runs()
    def render_runs(self):
        tree=self.table.tree;rows=[];m=self.m
        for g in self.groups:
            f,v,mode=g['config'];rows.append(dict(start=g['start'],end=g['end'],frequency=f,voltage=v,mode=mode,samples=g['count'],rate=g['rate_sum']/g['rate_n'] if g['rate_n'] else None,errors=g['error_sum']/g['error_n'] if g['error_n'] else None))
        self.row_data={str(r['start']):r for r in rows}
        if self.sort:
            k=self.sort;rows=sorted([r for r in rows if r[k] is not None],key=lambda r:r[k],reverse=self.desc)+[r for r in rows if r[k] is None]
        else:rows.reverse()
        labels=dict(zip(tree['columns'],['First observed','Last observed','MHz','Set mV','Mode','Samples','Avg '+self.rate_unit(),'Avg 5m HW %']))
        for k,label in labels.items():tree.heading(k,text=label+(' ↓' if self.desc else ' ↑') if k==self.sort else label)
        old=list(tree.get_children());fraction=tree.yview()[0];top=old[min(len(old)-1,int(fraction*len(old)))] if old else None;wanted=[]
        for r in rows:
            iid=str(r['start']);wanted.append(iid)
            vals=[m.display_time(r[k],self.app.prefs['clock'],date=True) if k in ('start','end') else m.fmt(health.display_rate(r[k],self.algorithm()) if k=='rate' else r[k],digits=3 if k=='rate' else 2 if k=='errors' else 0) for k in tree['columns']]
            if tree.exists(iid):tree.item(iid,values=vals)
            else:tree.insert('','end',iid=iid,values=vals)
        removed=set(old)-set(wanted)
        if removed:tree.delete(*removed)
        if list(tree.get_children())!=wanted:
            for i,iid in enumerate(wanted):tree.move(iid,'',i)
        if top in wanted:tree.yview_moveto(wanted.index(top)/len(wanted))
        self.table.appearance.restripe();self.table.schedule();self.update_detail()
    def maybe_refresh(self):
        if self.parent.winfo_ismapped() and time.monotonic()-self.last_refresh>=30:self.refresh()
    def refresh(self):
        self.last_refresh=time.monotonic();m=self.m;a=self.app
        try:host=a.host or m.base_url(a.ip.get());db=m.database()
        except Exception as e:self.info.set('History unavailable: '+str(e));return
        try:
            cutoff=(datetime.now(timezone.utc)-timedelta(hours=ca.PERIODS[self.period.get()])).isoformat()
            # Enumerate recent distinct chip identities without relying on current connection.
            found=set(health.identity(c) for c in a.latest_chips if c.get('host')==host)
            for (raw,) in db.execute('SELECT c.payload FROM chips c JOIN (SELECT id FROM samples WHERE host=? ORDER BY id DESC LIMIT 120) s ON c.sample_id=s.id',(host,)):
                key=health.identity(json.loads(raw));found.add(key)
            self.keys={f'{k[0]} • chain {k[1]} • chip {k[2]}':k for k in sorted((k for k in found if k),key=lambda k:(k[0],str(k[1]),str(k[2])))};self.combo.configure(values=list(self.keys))
            if self.selection.get() not in self.keys:self.selection.set(next(iter(self.keys),''))
            key=self.keys.get(self.selection.get());context=(host,key)
            if context!=self.context:self.baseline=None;self.selected_range=None;self.context=context
            interval=int(a.interval.get()) if hasattr(a,'interval') and str(a.interval.get()).isdigit() else 15
            if self.selected_range:cutoff,end=self.selected_range
            else:end=None
            self.points=health.read_history(db,host,key,cutoff,interval=interval,end=end) if key else []
            count=sum(not p.get('missing') for p in self.points);kind=next((p.get('rate_kind') for p in reversed(self.points) if p.get('rate_kind')),None)
            recovered=sum(len(p.get('recovered_windows',[])) for p in self.points)
            self.info.set(f'{count:,} chip samples • {kind or "rate unavailable"} • {recovered:,} recovered error values • latest 20,000 polls • '+('Selected tuning period' if end else 'Rolling graph range')+' • amber: startup/restart')
            tuning_cutoff=(datetime.now(timezone.utc)-timedelta(hours=ca.PERIODS[self.tuning_period.get()])).isoformat()
            tuning=health.read_history(db,host,key,tuning_cutoff,interval=interval) if key else []
            if ca.config(a.prefs)['tuning_exclude_startup']:tuning=[dict(p,missing=True) if ca.startup(p) else p for p in tuning]
            self.groups=health.runs(tuning);self.notes=dict(ca.notes_for(db,host,key,tuning_cutoff,datetime.now(timezone.utc).isoformat())) if key else {}
            self.points.sort(key=lambda p:datetime.fromisoformat(p['time']).timestamp());self.render_runs();self.draw()
            if key:self.update_summary(db,host,key)
            else:self.summary_text.set('Chip performance: —');self.peer_text.set('Matched board peers: —');self.error_text.set('Peak HW: —')
        except Exception as e:self.points=[];self.groups=[];self.render_runs();self.draw();self.info.set('History unavailable: '+str(e));self.summary_text.set('Chip performance: —');self.peer_text.set('Matched board peers: —');self.error_text.set('Peak HW: —')
        finally:db.close()
    def draw(self):
        previous_hover=self.hover
        m=self.m;self.states=[];self.legend_bounds={};self.transforms={};self.clear_hover();times=[datetime.fromisoformat(p['time']).timestamp() for p in self.points]
        for c,title,series in self.charts:
            c.delete('all');w=c.winfo_width();h=c.winfo_height();is_rate=series[0][0]=='rate_ghs';series=[(k,self.series_label(k,label),color) for k,label,color in series];c.create_text(8,10,text=f'{title} ({self.rate_unit()})' if is_rate else title,fill=m.FG,anchor='w')
            if w<120 or h<70:continue
            y0,bounds=draw_legend(c,[(label,color,k not in self.hidden) for k,label,color in series],w,top=30,muted=m.MUTED);self.legend_bounds[c]=(series,bounds)
            if not times or y0+15>=h-24:
                c.create_text(w/2,max(y0+6,h/2),text='No available samples' if not times else 'Enlarge chart to view samples',fill=m.MUTED);continue
            vals=[self.value(p,k) for p in self.points for k,_,_ in series];vals=[v for v in vals if v is not None]
            if not vals:c.create_text(w/2,max(y0+6,h/2),text='No available samples',fill=m.MUTED);continue
            lo=0 if len(series)>1 else max(0,min(vals)*.95);hi=max(max(vals)*1.05,lo+.001,1 if len(series)>1 else 0);x0=60;x1=w-12;y1=h-24
            font=tkfont.nametofont('TkDefaultFont');gutter=max(font.measure(label) for _,label,_ in series)+24
            ends=self.end_labels.get() and w-gutter-x0>=140 and y1-y0>=len(series)*(font.metrics('linespace')+3)
            if ends:x1-=gutter
            span=max(1,times[-1]-times[0]);X=lambda t:x0+(t-times[0])/span*(x1-x0);Y=lambda v,y1=y1,lo=lo,hi=hi,y0=y0:y1-(v-lo)/(hi-lo)*(y1-y0)
            for i in range(3):
                v=lo+(hi-lo)*i/2;y=Y(v);c.create_line(x0,y,x1,y,fill=m.GRID);c.create_text(x0-5,y,text=f'{v:.{max(3,min(6,math.ceil(-math.log10((hi-lo)/2)))) if len(series)==1 else 2}f}',anchor='e',fill=m.MUTED)
            fw.mark_chart(c,self.points,times,X,y0,y1)
            for j,(k,label,color) in enumerate(series):
                if k in self.hidden:continue
                segment=[]
                def flush():
                    if len(segment)>1:c.create_line(*[z for pt in segment for z in pt],fill=color,width=2,capstyle='round',joinstyle='round',tags=('trace','trace_'+k))
                    elif segment:
                        x,y=segment[0];c.create_oval(x-2,y-2,x+2,y+2,fill=color,outline='',tags=('trace','trace_'+k))
                prev=None
                for t,p in zip(times,self.points):
                    if prev is not None and t-prev>150:flush();segment=[]
                    prev=t;v=self.value(p,k)
                    if v is None:flush();segment=[]
                    else:segment.append((X(t),Y(v)))
                flush()
            if ends:
                # Only label series with a current endpoint; no label for stale data.
                labels=sorted([(Y(v),label,color) for k,label,color in series if k not in self.hidden and (v:=self.value(self.points[-1],k)) is not None])
                spacing=font.metrics('linespace')+3;positions=[]
                for yy,label,color in labels:positions.append(max(y0+spacing/2,yy,positions[-1]+spacing if positions else y0))
                if positions:
                    positions[-1]=min(positions[-1],y1-spacing/2)
                    for j in range(len(positions)-2,-1,-1):positions[j]=min(positions[j],positions[j+1]-spacing)
                for (yy,label,color),ly in zip(labels,positions):
                    c.create_line(x1,yy,x1+9,ly,fill=color,tags='end_label');c.create_text(x1+13,ly,text=label,anchor='w',fill=color,tags='end_label')
            for i in range(3):
                t=times[0]+(times[-1]-times[0])*i/2;c.create_text(X(t),h-10,text=m.display_time(t,self.app.prefs['clock'],False),anchor=('w','center','e')[i],fill=m.MUTED)
            self.states.append((c,x0,x1,y0,y1,times));self.transforms[c]=(series,Y)
        if previous_hover and previous_hover[0].winfo_ismapped():
            self.motion(*previous_hover)
    def clear_hover(self):
        self.hover=None
        for c,_,_ in self.charts:c.delete('hover')
        self.readout.set('Hover over either chart for matching chip values. Click a legend to hide/show its line.')
    def legend_hit(self,c,x,y):
        entry=self.legend_bounds.get(c)
        if entry is None:return None
        series,bounds=entry;i=legend_index(bounds,x,y)
        return series[i][0] if i is not None else None
    def legend_click(self,event):
        key=self.legend_hit(event.widget,event.x,event.y)
        if key is None:return
        if key in self.hidden:self.hidden.remove(key)
        else:self.hidden.add(key)
        self.draw()
    def motion(self,c,x,y=None):
        self.clear_hover();c.configure(cursor='hand2' if y is not None and self.legend_hit(c,x,y) else '');state=next((s for s in self.states if s[0]==c),None)
        if not state:return
        _,a,b,top,bottom,times=state
        if not a<=x<=b or (y is not None and not top<=y<=bottom):return
        self.hover=(c,x,y)
        target=times[0]+(x-a)/(b-a)*max(1,times[-1]-times[0]);i=bisect_left(times,target);i=min(len(times)-1,i);i=i-1 if i and abs(times[i-1]-target)<abs(times[i]-target) else i;p=self.points[i]
        for canvas,l,r,y0,y1,tt in self.states:
            xx=l+(times[i]-tt[0])/max(1,tt[-1]-tt[0])*(r-l);canvas.create_line(xx,y0,xx,y1,fill=self.m.MUTED,dash=(4,3),tags='hover')
            series,Y=self.transforms[canvas]
            for k,label,color in series:
                v=self.value(p,k)
                if v is not None and k not in self.hidden:
                    yy=Y(v);canvas.create_oval(xx-4,yy-4,xx+4,yy+4,outline=color,width=2,tags='hover')
        self.readout.set(self.m.display_time(p['time'],self.app.prefs['clock'],date=True)+'  |  '+'  •  '.join(label+': '+self.m.fmt(self.value(p,k),digits=3 if k=='rate_ghs' else 2) for k,label in [('rate_ghs',f'Chip hashrate ({self.rate_unit()})'),('hw_pct_1m','HW 1m %'),('hw_pct_5m','HW 5m %'),('hw_pct_60m','HW 60m %'),('frequency_mhz','MHz'),('board_set_mv','mV')]))

        self.draw_hover_tooltip(c,x,y,top,bottom,p)

    def draw_hover_tooltip(self,c,x,y,top,bottom,p):
        # Use the full canvas if the plot is too short, and reflow the four
        # measurements into columns instead of dropping the tooltip entirely.
        # Canvas items never take mouse focus away from the chart.
        m=self.m;header=m.display_time(p['time'],self.app.prefs['clock'],date=True)
        values=[(self.series_label(k,label),m.fmt(self.value(p,k),unit=' '+self.rate_unit() if k=='rate_ghs' else '%',digits=4 if k=='rate_ghs' else 2),color) for _,_,ss in self.charts for k,label,color in ss]
        font=tkfont.nametofont('TkDefaultFont');lh=font.metrics('linespace')+3
        w=c.winfo_width();h=c.winfo_height();pad=7;gap=14;layout=None
        # Prefer to keep the tooltip inside the plot. If necessary overlap the
        # non-data margin instead. Never resize either graph to fit a tooltip.
        for upper,lower in ((top,bottom),(4,h-4)):
            for cols in (1,2,4):
                rows=math.ceil(len(values)/cols)
                widths=[max((font.measure(label)+font.measure(v)+gap for label,v,_ in values[j::cols]),default=0) for j in range(cols)]
                tw=max(font.measure(header),sum(widths)+gap*(cols-1))+2*pad
                th=lh*(rows+1)+2*pad
                if tw<=w-8 and th<=lower-upper:
                    layout=(cols,widths,tw,th,upper,lower);break
            if layout:break
        if not layout:return # Extremely small window: synchronized text remains.
        cols,widths,tw,th,upper,lower=layout
        my=y if y is not None else top
        if x+12+tw<=w-4:tx=x+12
        elif x-12-tw>=4:tx=x-12-tw
        else:tx=max(4,min(x-tw/2,w-tw-4))
        if my+10+th<=lower:ty=my+10
        elif my-10-th>=upper:ty=my-10-th
        else:ty=max(upper,min(my+8,lower-th))
        tags=('hover','hover_tooltip')
        c.create_rectangle(tx,ty,tx+tw,ty+th,fill=m.PANEL,outline=m.ACC,tags=tags)
        c.create_text(tx+pad,ty+pad+lh/2,text=header,anchor='w',fill=m.FG,font=font,tags=tags)
        for i,(label,v,color) in enumerate(values):
            row,col=divmod(i,cols);left=tx+pad+sum(widths[:col])+gap*col
            yy=ty+pad+(row+1.5)*lh
            c.create_text(left,yy,text=label,anchor='w',fill=color,font=font,tags=tags)
            c.create_text(left+widths[col],yy,text=v,anchor='e',fill=m.FG,font=font,tags=tags)
