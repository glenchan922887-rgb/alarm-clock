"""桌面闹钟 —— 只用 Python 标准库（Windows）。双击本文件即可运行。"""

import ctypes
import json
import math
import struct
import tempfile
import tkinter as tk
import wave
import winsound
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import messagebox

DATA_FILE = Path(__file__).with_name("alarms.json")
SOUND_FILE = Path(tempfile.gettempdir()) / "desk_alarm_tone.wav"

REPEATS = {
    "仅一次": range(7),
    "每天": range(7),
    "工作日": range(5),      # 周一至周五
    "周末": (5, 6),
}
SNOOZE_MINUTES = 5
RING_LIMIT_SECONDS = 120          # 无人理会时自动贪睡
MISSED_AFTER = timedelta(minutes=5)  # 超过这个时间就算错过，不再响铃
WEEKDAYS = "一二三四五六日"

BG = "#FFF5FB"
CARD = "#FFFFFF"
INK = "#2D1B4E"
MUTED = "#8E7FA8"
FIELD = "#F4EEFF"
HEADER = ("#6A35FF", "#E5399E", "#FF8A3D")   # 紫 → 粉 → 橙
ACCENT = ("#FF4D8D", "#FF9A3D")
REPEAT_COLORS = {
    "仅一次": ("#FF4D8D", "#FF7A6B"),
    "每天": ("#7B4DFF", "#B45CFF"),
    "工作日": ("#0091FF", "#00C2D1"),
    "周末": ("#FF8A00", "#FFB800"),
}
OFF = ("#C9C2D6", "#D8D2E3")
FONT = "Microsoft YaHei UI"
DIGITS = "Segoe UI"


def header_slice(x, w, total):
    """横向渐变背景上 x 到 x+w 这一段的颜色。"""
    return tuple("#%02x%02x%02x" % mix(HEADER, (x + w * k / 4) / total) for k in range(5))


def mix(colors, t):
    """在多个颜色之间按 t (0–1) 取渐变色。"""
    t = min(max(t, 0), 1) * (len(colors) - 1)
    i = min(int(t), len(colors) - 2)
    a, b = colors[i], colors[i + 1]
    return tuple(round(int(a[k:k + 2], 16) * (1 - (t - i)) + int(b[k:k + 2], 16) * (t - i))
                 for k in (1, 3, 5))


_images = {}


def rounded(w, h, r, colors, bg):
    """生成抗锯齿的圆角渐变图片（Tk 自带的画布图形边缘是锯齿状的）。"""
    key = (w, h, r, colors, bg)
    if key not in _images:
        under = (bg, bg) if isinstance(bg, str) else bg
        columns = [mix(colors, x / max(w - 1, 1)) for x in range(w)]
        plain = ["#%02x%02x%02x" % c for c in columns]
        rows = []
        for y in range(h):
            row = plain.copy()
            dy = max(r - (y + 0.5), (y + 0.5) - (h - r), 0)
            if dy:
                for x in (*range(r), *range(w - r, w)):
                    dx = max(r - (x + 0.5), (x + 0.5) - (w - r), 0)
                    cover = min(max(r - math.hypot(dx, dy) + 0.5, 0), 1)
                    back = mix(under, (x + 0.5) / w)
                    row[x] = "#%02x%02x%02x" % tuple(
                        round(f * cover + b * (1 - cover)) for f, b in zip(columns[x], back))
            rows.append("{" + " ".join(row) + "}")
        image = tk.PhotoImage(width=w, height=h)
        image.put(" ".join(rows))
        _images[key] = image
    return _images[key]


def next_fire(hour, minute, repeat, now):
    """返回严格晚于 now 的下一次响铃时间。"""
    for offset in range(8):
        t = (now + timedelta(days=offset)).replace(
            hour=hour, minute=minute, second=0, microsecond=0)
        if t > now and t.weekday() in REPEATS[repeat]:
            return t
    raise ValueError(repeat)


def make_tone(path):
    """生成一段“嘀嘀嘀嘀 + 停顿”的提示音。"""
    rate = 22050
    beep = [int(14000 * math.sin(2 * math.pi * 1047 * i / rate))
            for i in range(int(rate * 0.12))]
    gap = [0] * int(rate * 0.08)
    samples = (beep + gap) * 4 + [0] * int(rate * 0.6)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(struct.pack(f"<{len(samples)}h", *samples))


class AlarmClock:
    def __init__(self, root):
        self.root = root
        self.alarms = []      # {hour, minute, repeat, label, enabled, next, snooze}
        self.ringing = {}     # id(alarm) -> 响铃窗口
        root.title("桌面闹钟")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.build_ui()
        make_tone(SOUND_FILE)
        missed = self.load()
        self.refresh()
        self.tick()
        if missed:
            root.after(200, lambda: messagebox.showwarning(
                "错过的闹钟", "程序未运行期间错过了：\n" + "\n".join(missed)))

    # ---------- 界面 ----------
    def px(self, v):
        return round(v * self.scale)

    def box(self, canvas, x, y, w, h, r, colors, bg, tags=()):
        image = rounded(self.px(w), self.px(h), self.px(r), colors, bg)
        return canvas.create_image(self.px(x), self.px(y), image=image,
                                   anchor="nw", tags=tags)

    def text(self, canvas, x, y, text, size, color, bold=False, family=FONT,
             anchor="center", tags=()):
        # 用负数表示像素字号，让文字和图形按同一比例缩放
        font = (family, -self.px(size), "bold" if bold else "normal")
        return canvas.create_text(self.px(x), self.px(y), text=text, fill=color,
                                  font=font, anchor=anchor, tags=tags)

    def canvas(self, parent, w, h, bg=BG):
        return tk.Canvas(parent, width=self.px(w), height=self.px(h), bg=bg,
                         highlightthickness=0, bd=0)

    def clickable(self, canvas, tag, command):
        canvas.tag_bind(tag, "<Button-1>", lambda e: command())
        canvas.tag_bind(tag, "<Enter>", lambda e: canvas.config(cursor="hand2"))
        canvas.tag_bind(tag, "<Leave>", lambda e: canvas.config(cursor=""))

    def build_ui(self):
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.root.configure(bg=BG)

        # 顶部渐变时钟
        self.header = self.canvas(self.root, 420, 176)
        self.header.pack()
        width, height = self.px(420), self.px(176)
        for x in range(width):
            self.header.create_line(x, 0, x, height, fill="#%02x%02x%02x" % mix(HEADER, x / width))
        self.date_item = self.text(self.header, 210, 26, "", 14, "white")
        self.time_item = self.text(self.header, 210, 80, "", 64, "white", True, DIGITS)
        self.box(self.header, 90, 130, 240, 30, 15, ("#FFFFFF", "#FFFFFF"), header_slice(90, 240, 420))
        self.next_item = self.text(self.header, 210, 145, "", 13, "#C2187A", True)

        # 新建闹钟卡片
        form = self.canvas(self.root, 420, 208)
        form.pack()
        self.box(form, 16, 12, 388, 190, 20, (CARD, CARD), BG)
        soon = datetime.now() + timedelta(minutes=1)
        self.hour = tk.StringVar(value=f"{soon.hour:02d}")
        self.minute = tk.StringVar(value=f"{soon.minute:02d}")
        self.repeat = tk.StringVar(value="仅一次")
        self.label = tk.StringVar()
        self.stepper(form, 32, self.hour, 24, "#7B4DFF")
        self.text(form, 121, 55, ":", 30, INK, True, DIGITS)
        self.stepper(form, 134, self.minute, 60, "#FF4D8D")

        self.box(form, 232, 28, 156, 54, 16, ACCENT, CARD, "add")
        self.text(form, 310, 55, "＋ 添加闹钟", 16, "white", True, tags="add")
        self.clickable(form, "add", self.add)

        self.form = form
        self.draw_repeats()

        self.box(form, 32, 144, 356, 40, 12, (FIELD, FIELD), CARD)
        self.text(form, 46, 164, "备注", 13, MUTED, anchor="w")
        entry = tk.Entry(form, textvariable=self.label, bd=0, bg=FIELD, fg=INK,
                         insertbackground=INK, font=(FONT, -self.px(15)))
        form.create_window(self.px(88), self.px(164), window=entry, anchor="w",
                           width=self.px(286))
        entry.bind("<Return>", lambda e: self.add())

        # 闹钟列表（屏幕矮时自动缩短）
        room = self.root.winfo_screenheight() / self.scale - 176 - 208 - 100
        self.list_height = int(min(max(room, 100), 268))
        self.list = self.canvas(self.root, 420, self.list_height)
        self.list.pack(pady=(0, self.px(10)))
        self.list.config(yscrollincrement=self.px(20))
        self.root.bind("<MouseWheel>", self.scroll)

    def stepper(self, canvas, x, var, limit, color):
        """带上下箭头的数字框，也支持直接输入和鼠标滚轮。"""
        def step(delta):
            try:
                value = int(var.get())
            except ValueError:
                value = 0
            var.set(f"{(value + delta) % limit:02d}")
            return "break"

        self.box(canvas, x, 28, 76, 54, 14, (FIELD, FIELD), CARD)
        entry = tk.Entry(canvas, textvariable=var, bd=0, bg=FIELD, fg=color,
                         justify="center", insertbackground=color,
                         font=(DIGITS, -self.px(28), "bold"))
        canvas.create_window(self.px(x + 30), self.px(55), window=entry,
                             width=self.px(46))
        for y, arrow, delta in ((43, "▲", 1), (67, "▼", -1)):
            tag = f"step{x}{delta}"
            self.text(canvas, x + 63, y, arrow, 11, color, tags=tag)
            self.clickable(canvas, tag, lambda d=delta: step(d))
        entry.bind("<MouseWheel>", lambda e: step(1 if e.delta > 0 else -1))
        entry.bind("<Up>", lambda e: step(1))
        entry.bind("<Down>", lambda e: step(-1))
        entry.bind("<Return>", lambda e: self.add())

    def draw_repeats(self):
        self.form.delete("repeats")
        for i, name in enumerate(REPEATS):
            tag = f"repeat{i}"
            chosen = name == self.repeat.get()
            x = 32 + i * 91
            self.box(self.form, x, 96, 83, 34, 17,
                     REPEAT_COLORS[name] if chosen else (FIELD, FIELD), CARD, ("repeats", tag))
            self.text(self.form, x + 41.5, 113, name, 13, "white" if chosen else MUTED,
                      chosen, tags=("repeats", tag))
            self.clickable(self.form, tag, lambda n=name: (self.repeat.set(n), self.draw_repeats()))

    def scroll(self, event):
        if event.widget is self.list and self.list.yview() != (0.0, 1.0):
            self.list.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def refresh(self):
        c = self.list
        c.delete("all")
        self.alarms.sort(key=lambda a: (a["hour"], a["minute"]))
        if not self.alarms:
            middle = self.list_height / 2
            self.text(c, 210, middle - 16, "⏰", 34, "#B45CFF", family="Segoe UI Emoji")
            self.text(c, 210, middle + 28, "还没有闹钟，添加一个吧", 14, MUTED)
        for i, a in enumerate(self.alarms):
            self.card(a, i, 4 + i * 86)
        total = max(len(self.alarms) * 86 + 4, self.list_height)
        c.config(scrollregion=(0, 0, self.px(420), self.px(total)))

    def card(self, a, i, y):
        c, on = self.list, a["enabled"]
        colors = REPEAT_COLORS[a["repeat"]] if on else OFF
        if not on:
            state = "已关闭"
        elif a["snooze"]:
            state = f"贪睡至 {a['snooze']:%H:%M}"
        else:
            state = f"{a['next']:%m-%d} 周{WEEKDAYS[a['next'].weekday()]}"
        self.box(c, 16, y, 388, 76, 18, colors, BG)
        self.text(c, 34, y + 38, f"{a['hour']:02d}:{a['minute']:02d}", 34, "white",
                  True, DIGITS, "w")
        label = a["label"] or "闹钟"
        if len(label) > 9:
            label = label[:9] + "…"
        self.text(c, 142, y + 27, label, 15, "white", True, anchor="w")
        self.text(c, 142, y + 52, f"{a['repeat']} · {state}", 12, "white", anchor="w")

        # 开关
        switch, remove = f"switch{i}", f"remove{i}"
        middle = mix(colors, 0.82)
        behind = "#%02x%02x%02x" % middle
        track = ("#FFFFFF", "#FFFFFF") if on else ("#A99FBB", "#A99FBB")
        self.box(c, 302, y + 25, 50, 26, 13, track, behind, switch)
        knob = colors[0] if on else "#FFFFFF"
        self.box(c, 329 if on else 305, y + 28, 20, 20, 10, (knob, knob), track[0], switch)
        self.clickable(c, switch, lambda: self.toggle(a))
        # 删除（透明背景不可点，所以垫一个同色方块扩大点击区域）
        c.create_rectangle(self.px(366), self.px(y + 22), self.px(398), self.px(y + 54),
                           fill="#%02x%02x%02x" % mix(colors, 0.945), width=0, tags=remove)
        self.text(c, 382, y + 38, "✕", 15, "white", True, tags=remove)
        self.clickable(c, remove, lambda: self.confirm_delete(a))

    # ---------- 操作 ----------
    def add(self):
        try:
            hour, minute = int(self.hour.get()), int(self.minute.get())
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
        except ValueError:
            messagebox.showerror("时间无效", "小时应为 0–23，分钟应为 0–59。")
            return
        repeat = self.repeat.get()
        self.alarms.append({
            "hour": hour, "minute": minute, "repeat": repeat,
            "label": self.label.get().strip(), "enabled": True,
            "next": next_fire(hour, minute, repeat, datetime.now()), "snooze": None})
        self.label.set("")
        self.changed()

    def toggle(self, a):
        self.close_ring(a)
        a["enabled"] = not a["enabled"]
        a["snooze"] = None
        if a["enabled"]:
            a["next"] = next_fire(a["hour"], a["minute"], a["repeat"], datetime.now())
        self.changed()

    def confirm_delete(self, a):
        if messagebox.askyesno("删除闹钟", f"删除 {a['hour']:02d}:{a['minute']:02d} 的闹钟？"):
            self.delete(a)

    def delete(self, a):
        if a in self.alarms:
            self.close_ring(a)
            self.alarms.remove(a)
            self.changed()

    def changed(self):
        self.save()
        self.refresh()

    # ---------- 计时与响铃 ----------
    def tick(self):
        # 先安排下一次，保证某次出错也不会让闹钟停摆
        self.root.after(500, self.tick)
        now = datetime.now()
        self.header.itemconfig(self.time_item, text=f"{now:%H:%M:%S}")
        self.header.itemconfig(
            self.date_item, text=f"{now:%Y年%m月%d日}  星期{WEEKDAYS[now.weekday()]}")

        for a in list(self.alarms):
            if not a["enabled"]:
                continue
            due = a["snooze"] or a["next"]
            if now >= due:
                missed = now - due > MISSED_AFTER   # 例如电脑刚从睡眠中唤醒
                self.advance(a, now)
                self.changed()
                self.ring(a, due, missed)

        pending = [a["snooze"] or a["next"] for a in self.alarms if a["enabled"]]
        if pending:
            left = int((min(pending) - now).total_seconds()) + 59
            days, rest = divmod(max(left, 0) // 60, 1440)
            hours, mins = divmod(rest, 60)
            text = (f"{days}天" if days else "") + (f"{hours}小时" if hours else "")
            text = f"{text}{mins}分钟后响铃"
        else:
            text = "没有开启的闹钟"
        self.header.itemconfig(self.next_item, text=text)

    def advance(self, a, now):
        """闹钟到点后，安排下一次（一次性闹钟则关闭）。"""
        a["snooze"] = None
        if a["repeat"] == "仅一次":
            a["enabled"] = False
        else:
            a["next"] = next_fire(a["hour"], a["minute"], a["repeat"], now)

    def ring(self, a, due, missed):
        self.close_ring(a)
        win = tk.Toplevel(self.root)
        win.title("错过的闹钟" if missed else "闹钟响了")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        body = self.canvas(win, 360, 250, "#7B4DFF")
        body.pack()
        for x in range(self.px(360)):
            body.create_line(x, 0, x, self.px(250),
                             fill="#%02x%02x%02x" % mix(HEADER, x / self.px(360)))
        self.text(body, 180, 38, "⏰", 34, "white", family="Segoe UI Emoji")
        self.text(body, 180, 92, f"{due:%H:%M}", 52, "white", True, DIGITS)
        label = a["label"] or "时间到了！"
        self.text(body, 180, 140, label if len(label) <= 18 else label[:18] + "…",
                  17, "white", True)
        for x, w, caption, color, command, tag in (
                (30, 120, "停止", "#E5399E", lambda: self.close_ring(a), "stop"),
                (164, 166, f"{SNOOZE_MINUTES} 分钟后再响", "#6A35FF",
                 lambda: self.snooze(a), "snooze")):
            self.box(body, x, 176, w, 48, 24, ("#FFFFFF", "#FFFFFF"),
                     header_slice(x, w, 360), tag)
            self.text(body, x + w / 2, 200, caption, 16, color, True, tags=tag)
            self.clickable(body, tag, command)
        win.protocol("WM_DELETE_WINDOW", lambda: self.close_ring(a))

        win.update_idletasks()
        x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (win.winfo_screenheight() - win.winfo_reqheight()) // 3
        win.geometry(f"+{x}+{y}")
        win.lift()
        win.focus_force()
        self.ringing[id(a)] = win

        if not missed:
            win.sound = True
            winsound.PlaySound(str(SOUND_FILE), winsound.SND_FILENAME
                               | winsound.SND_ASYNC | winsound.SND_LOOP)
            win.after(RING_LIMIT_SECONDS * 1000, lambda: self.snooze(a))

    def snooze(self, a):
        self.close_ring(a)
        a["enabled"] = True
        a["snooze"] = datetime.now() + timedelta(minutes=SNOOZE_MINUTES)
        self.changed()

    def close_ring(self, a):
        win = self.ringing.pop(id(a), None)
        if win:
            win.destroy()
        if not any(getattr(w, "sound", False) for w in self.ringing.values()):
            winsound.PlaySound(None, 0)

    # ---------- 存取 ----------
    def save(self):
        data = [{**a, "next": a["next"].isoformat(),
                 "snooze": a["snooze"].isoformat() if a["snooze"] else None}
                for a in self.alarms]
        tmp = DATA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(DATA_FILE)

    def load(self):
        """读取闹钟，返回程序关闭期间错过的闹钟说明。"""
        if not DATA_FILE.exists():
            return []
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            for a in data:
                a["next"] = datetime.fromisoformat(a["next"])
                a["snooze"] = a["snooze"] and datetime.fromisoformat(a["snooze"])
        except (OSError, ValueError, KeyError, TypeError):
            backup = DATA_FILE.with_suffix(".bak")
            DATA_FILE.replace(backup)
            return [f"（闹钟数据损坏，已备份为 {backup.name}）"]
        self.alarms = data
        now = datetime.now()
        missed = []
        for a in self.alarms:
            due = a["snooze"] or a["next"]
            if a["enabled"] and now - due > MISSED_AFTER:
                missed.append(f"{due:%m-%d %H:%M}  {a['label']}")
                self.advance(a, now)
        if missed:
            self.save()
        return missed

    def quit(self):
        if any(a["enabled"] for a in self.alarms) and not messagebox.askyesno(
                "退出闹钟", "退出后闹钟不会响铃（最小化则可以）。\n确定要退出吗？"):
            return
        winsound.PlaySound(None, 0)
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 高分屏下文字清晰
    except (AttributeError, OSError):
        pass
    # 防止重复打开导致两个窗口同时响铃、互相覆盖数据
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "DeskAlarmClockSingleInstance")
    already_running = ctypes.get_last_error() == 183
    root = tk.Tk()
    if already_running:
        root.withdraw()
        messagebox.showinfo("桌面闹钟", "闹钟已经在运行了，请在任务栏中查看。")
        return
    AlarmClock(root)
    root.mainloop()


if __name__ == "__main__":
    main()
