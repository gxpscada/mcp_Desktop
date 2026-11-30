"""Bounded live numeric chart, drawn on Tk's canvas."""
import math
import csv
import json
import tempfile
from collections import deque
from array import array
import tkinter as tk
from tkinter import ttk, filedialog, messagebox


def y_ticks(ymin, ymax, pixels):
    # Целые индексы сетки исключают накопление ошибки при прибавлении 0.02.
    label_step = max(1, math.ceil((ymax-ymin)*10/max(1, pixels//35)))
    first = math.ceil(ymin*10/label_step)
    last = math.floor(ymax*10/label_step)
    major = [i*label_step/10 for i in range(first, last+1)]
    lo, hi = math.ceil(ymin*50), math.floor(ymax*50)
    if hi-lo <= pixels:
        indices = range(lo, hi+1)
    else:
        # На широком диапазоне несколько линий попадают в один пиксель.
        indices = sorted({round(lo+(hi-lo)*i/max(1, pixels)) for i in range(pixels+1)})
    minor = [i/50 for i in indices if i % (5*label_step)]
    return major, minor


class TemperaturePlot(ttk.Frame):
    colors = ('#1976d2', '#d84315', '#388e3c', '#8e24aa', '#00838f', '#ad1457', '#6d4c41', '#455a64')

    def __init__(self, parent):
        super().__init__(parent)
        self.points = deque(maxlen=2000)
        # Полная история на диске: лимит графика не обрезает CSV.
        self.history = tempfile.TemporaryFile(mode='w+t', encoding='utf-8')
        self.history_offsets = array('Q')
        self.view_start = None  # None — следовать за новыми измерениями.
        self.bind('<Destroy>', self._close_history, add='+')
        self.origin = None
        self.pending_break = False
        self.time_offset = 0.0
        self.last_timestamp = None
        self.sample_interval = 0.1
        self.dirty = True
        self.selected = []
        self.names = []
        bar = ttk.Frame(self)
        bar.pack(fill='x')
        self.series_bar = ttk.Frame(self)
        self.series_bar.pack(fill='x')
        self.group = tk.StringVar(value='Все')
        self.group_choice = ttk.Combobox(bar, textvariable=self.group, state='readonly',
            values=('Все', 'Температура', 'АЦП', 'Сопротивление', 'Регистры / флаги'))
        self.group_choice.pack(side='left')
        self.group_choice.bind('<<ComboboxSelected>>', lambda _: self.redraw())
        ttk.Label(bar, text='Отсчётов на экране:').pack(side='left', padx=(12, 4))
        self.point_limit = tk.StringVar(value='2000')
        limit_entry = ttk.Spinbox(bar, from_=10, to=200000, increment=100,
                                 textvariable=self.point_limit, width=7)
        limit_entry.pack(side='left')
        limit_entry.bind('<Return>', lambda _: self.apply_limit_dialog())
        ttk.Button(bar, text='Применить', command=self.apply_limit_dialog).pack(side='left', padx=4)
        ttk.Button(bar, text='К текущим', command=self.show_latest).pack(side='left')
        ttk.Button(bar, text='Очистить', command=self.clear).pack(side='right')
        ttk.Button(bar, text='Экспорт CSV', command=self.export_dialog).pack(side='right')
        ttk.Label(self, text='Время, с, без пауз между запусками • ошибки — разрывы • CSV содержит всю историю').pack(anchor='w')
        self.canvas = tk.Canvas(self, background='white', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.history_scroll = ttk.Scrollbar(self, orient='horizontal', command=self.scroll_history)
        self.history_scroll.pack(side='bottom', fill='x', before=self.canvas)
        self.history_scroll.set(0, 1)
        self.canvas.bind('<Configure>', lambda _: self.redraw())

    def clear(self):
        self.points.clear()
        self.history.seek(0)
        self.history.truncate()
        self.history_offsets = array('Q')
        self.view_start = None
        self.history_scroll.set(0, 1)
        self.origin = None
        self.pending_break = False
        self.time_offset = 0.0
        self.last_timestamp = None
        self.sample_interval = 0.1
        self.names.clear()
        self.selected.clear()
        for child in self.series_bar.winfo_children(): child.destroy()
        self.redraw()

    def resume(self):
        self.pending_break = bool(self.history_offsets)

    def update_scrollbar(self):
        total = len(self.history_offsets)
        start = max(0, total-self.points.maxlen) if self.view_start is None else self.view_start
        self.history_scroll.set(start/total if total else 0,
                                min(1, (start+len(self.points))/total) if total else 1)

    def load_window(self, start, limit=None):
        limit = limit or self.points.maxlen
        total = len(self.history_offsets)
        start = max(0, min(start, max(0, total-limit)))
        window = deque(maxlen=limit)
        try:
            if total:
                self.history.seek(self.history_offsets[start])
                for _ in range(min(limit, total-start)):
                    timestamp, values = json.loads(self.history.readline())[:2]
                    window.append((timestamp, [values.get(name) for name in self.names]))
        finally:
            self.history.seek(0, 2)
        self.points = window
        self.view_start = None if start+limit >= total else start
        self.update_scrollbar()
        self.redraw()

    def scroll_history(self, action, value, units=None):
        total = len(self.history_offsets)
        start = max(0, total-self.points.maxlen) if self.view_start is None else self.view_start
        if action == 'moveto':
            start = round(float(value)*total)
        elif action == 'scroll':
            start += int(value)*(max(1, self.points.maxlen*9//10) if units == 'pages' else 1)
        self.load_window(start)

    def show_latest(self):
        self.load_window(max(0, len(self.history_offsets)-self.points.maxlen))

    def apply_limit_dialog(self):
        try:
            self.apply_limit()
        except (ValueError, OSError) as exc:
            messagebox.showerror('Отсчёты на графике', str(exc), parent=self)

    def apply_limit(self):
        try:
            limit = int(self.point_limit.get().strip())
        except ValueError:
            raise ValueError('Введите целое число от 10 до 200000') from None
        if not 10 <= limit <= 200000:
            raise ValueError('Количество отсчётов: от 10 до 200000')
        if limit == self.points.maxlen:
            return
        start = max(0, len(self.history_offsets)-limit) if self.view_start is None else self.view_start
        self.point_limit.set(str(limit))
        self.load_window(start, limit)

    def _close_history(self, event):
        if event.widget is self:
            self.history.close()

    def enabled_indices(self):
        return [i for i, var in enumerate(self.selected) if var.get() and
                (self.group.get() == 'Все' or self.category(self.names[i]) == self.group.get())]

    def export_csv(self, path):
        names = [self.names[i] for i in self.enabled_indices()]
        if not self.points or not names:
            raise ValueError('Нет данных или не выбраны ряды графика')
        count = 0
        self.history.seek(0)
        try:
            with open(path, 'w', encoding='utf-8-sig', newline='') as output:
                writer = csv.writer(output)
                writer.writerow(['time_s', *names])
                for line in self.history:
                    timestamp, values = json.loads(line)[:2]
                    writer.writerow([format(timestamp, '.9f'),
                                     *[int(values[name]) if isinstance(values.get(name), bool)
                                       else values.get(name) for name in names]])
                    count += 1
        finally:
            self.history.seek(0, 2)
        return count

    def export_dialog(self):
        if not self.points or not self.enabled_indices():
            messagebox.showinfo('Экспорт CSV', 'Нет данных или не выбраны ряды графика', parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, title='Сохранить выбранные графики за весь сеанс',
            initialfile='graph.csv', defaultextension='.csv', filetypes=[('CSV', '*.csv')])
        if not path:
            return
        try:
            count = self.export_csv(path)
            messagebox.showinfo('Экспорт CSV', f'Сохранено строк: {count}\nВремя — секунды от первой точки без пауз между запусками.\n{path}', parent=self)
        except (OSError, ValueError) as exc:
            messagebox.showerror('Экспорт CSV', str(exc), parent=self)

    @staticmethod
    def category(name):
        if name.startswith('T') and '_C' in name: return 'Температура'
        if name.startswith('ADC'): return 'АЦП'
        if name.startswith('R') and '_ohm' in name: return 'Сопротивление'
        return 'Регистры / флаги'

    def add(self, timestamp, values):
        values = dict(values)
        for key in list(values):
            if key.endswith('_C_float'):
                values[key[:-6]] = values.pop(key)
        values = {k: v for k, v in values.items() if v is None or type(v) in (int, float, bool)}
        if not values:
            return
        if self.origin is None:
            self.origin = timestamp
        for name in values:
            if name not in self.names:
                self.names.append(name)
                var = tk.BooleanVar(value=True)
                self.selected.append(var)
                i = len(self.names)-1
                ttk.Checkbutton(self.series_bar, text=name, variable=var, command=self.redraw).grid(row=i//8, column=i%8, sticky='w')
                for _, row in self.points: row.append(None)
        row = []
        for name in self.names:
            value = values.get(name)
            row.append(value if isinstance(value, (int, float)) and math.isfinite(value) else None)
        if self.last_timestamp is not None:
            if self.pending_break:
                # Возобновление — следующий отсчёт с прежним шагом, без времени паузы.
                self.time_offset += timestamp-self.last_timestamp-self.sample_interval
            elif timestamp > self.last_timestamp:
                self.sample_interval = timestamp-self.last_timestamp
        self.pending_break = False
        self.last_timestamp = timestamp
        elapsed = timestamp-self.origin-self.time_offset
        if self.view_start is None:
            self.points.append((elapsed, row))
        self.history_offsets.append(self.history.tell())
        self.history.write(json.dumps([elapsed, dict(zip(self.names, row))],
                                      ensure_ascii=False, allow_nan=False)+'\n')
        self.update_scrollbar()
        if self.view_start is None:
            self.dirty = True

    def redraw(self):
        self.dirty = False
        c = self.canvas
        c.delete('all')
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 200)
        left, top, right, bottom = 65, 25, w-20, h-45
        enabled = self.enabled_indices()
        values = [row[i] for _, row in self.points for i in enabled if row[i] is not None]
        if not values:
            c.create_text(w/2, h/2, text='Ожидание данных выбранной группы', fill='#555555')
            return
        ymin, ymax = min(values), max(values)
        margin = max((ymax-ymin)*.1, .1)
        ymin -= margin; ymax += margin
        xmin, xmax = self.points[0][0], max(self.points[-1][0], self.points[0][0]+1)
        def xy(t, v):
            return left+(t-xmin)/(xmax-xmin)*(right-left), bottom-(v-ymin)/(ymax-ymin)*(bottom-top)
        major, minor = y_ticks(ymin, ymax, int(bottom-top))
        for v in minor:
            y = xy(xmin, v)[1]
            c.create_line(left, y, right, y, fill='#f0f1f3', tags='minor_grid')
        for v in major:
            y = xy(xmin, v)[1]
            c.create_line(left, y, right, y, fill='#d5d8dd', tags='major_grid')
            c.create_text(left-7, y, text=f'{v:.1f}', anchor='e', tags='y_label')
        for n in range(6):
            t = xmin+(xmax-xmin)*n/5
            x = xy(t, ymin)[0]
            c.create_text(x, bottom+15, text=f'{t:.1f}')
        for i in enabled:
            segment = []
            def draw():
                if len(segment) >= 4:
                    c.create_line(*segment, fill=self.colors[i % len(self.colors)], width=2)
                elif segment:
                    x, y = segment
                    c.create_oval(x-2, y-2, x+2, y+2, fill=self.colors[i % len(self.colors)], outline='')
            for t, row in self.points:
                if row[i] is None:
                    draw(); segment = []
                else:
                    segment.extend(xy(t, row[i]))
            draw()
            c.create_text(left+i*70, 12, text=self.names[i], fill=self.colors[i % len(self.colors)], anchor='w')
