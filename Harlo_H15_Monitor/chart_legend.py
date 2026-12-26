"""Shared, wrapping, color-keyed canvas legends for monitor charts."""
from tkinter import font as tkfont


def draw_legend(canvas, entries, width, top=14, muted='#a6b6a7'):
    """entries: (label, color, visible). Return plot top and clickable bounds."""
    font=('Segoe UI',9)
    measure=tkfont.Font(root=canvas,font=font)
    row=max(20,measure.metrics('linespace')+5)
    x,y=10,top
    bounds=[]
    for i,(label,color,visible) in enumerate(entries):
        full=measure.measure(label)+35
        if x>10 and x+full>width-8:x=10;y+=row
        available=max(15,width-x-35)
        shown=label
        if measure.measure(shown)>available:
            while shown and measure.measure(shown+'…')>available:shown=shown[:-1]
            shown+='…'
        extent=min(full,max(26,width-x-5))
        tag='legend_'+str(i);tags=('legend',tag)
        ink=color if visible else muted
        canvas.create_line(x,y,x+16,y,fill=ink,width=3,capstyle='round',tags=tags)
        canvas.create_text(x+22,y,text=shown,anchor='w',fill=ink,font=(*font,'normal' if visible else 'overstrike'),tags=tags)
        bounds.append((x-3,y-row/2,x+extent-5,y+row/2,i))
        x+=extent+4
    return y+row/2+7,bounds


def legend_index(bounds,x,y):
    return next((i for l,t,r,b,i in bounds if l<=x<=r and t<=y<=b),None)
