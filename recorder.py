import customtkinter as ctk
import tkinter as tk
from tkinter import messagebox, ttk
import pynput
from pynput import mouse, keyboard
import time
import threading
import json
import os
import ctypes
import platform
import datetime
import winreg  # 关键：引入 Windows 注册表模块，用于精准读取系统颜色

# --- 1. 核心外观设置 ---
ctk.set_appearance_mode("System") 
ctk.set_default_color_theme("blue") 

# Windows 高分屏模糊修复
try:
    if platform.system() == "Windows":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
except:
    pass

DATA_FILE = "macros.json"

class ActionRecorder:
    def __init__(self):
        self.events = []; self.start_time = 0; self.recording = False
        self.mouse_listener = None; self.keyboard_listener = None

    def start(self):
        self.events = []; self.start_time = time.time(); self.recording = True
        self.mouse_listener = mouse.Listener(on_move=self.on_move, on_click=self.on_click, on_scroll=self.on_scroll)
        self.keyboard_listener = keyboard.Listener(on_press=self.on_press, on_release=self.on_release)
        self.mouse_listener.start(); self.keyboard_listener.start()

    def stop(self):
        self.recording = False
        if self.mouse_listener: self.mouse_listener.stop()
        if self.keyboard_listener: self.keyboard_listener.stop()

    def add_event(self, etype, data):
        if self.recording: self.events.append({"type": etype, "time": time.time()-self.start_time, "data": data})

    def on_move(self, x, y): self.add_event("move", {"x": x, "y": y})
    def on_click(self, x, y, button, pressed): self.add_event("click", {"x": x, "y": y, "button": str(button), "pressed": pressed})
    def on_scroll(self, x, y, dx, dy): self.add_event("scroll", {"x": x, "y": y, "dx": dx, "dy": dy})
    def on_press(self, key): self.add_event("key_press", {"vk": key.vk} if hasattr(key, 'vk') else {"key": str(key)})
    def on_release(self, key): 
        self.add_event("key_release", {"vk": key.vk} if hasattr(key, 'vk') else {"key": str(key)})
        if key == keyboard.Key.esc: self.recording = False; return False

class ActionPlayer:
    def __init__(self):
        self.mouse = mouse.Controller(); self.kb = keyboard.Controller(); self.playing = False

    def play(self, events, speed=1.0):
        if not events: return
        self.playing = True; start_t = time.time()
        btn_map = {"Button.left": mouse.Button.left, "Button.right": mouse.Button.right, "Button.middle": mouse.Button.middle}
        
        for ev in events:
            if not self.playing: break
            if speed > 0:
                wait = (start_t + (ev['time']/speed)) - time.time()
                if wait > 0.001: time.sleep(wait)
            
            d = ev['data']; t = ev['type']
            try:
                if t == "move": self.mouse.position = (d['x'], d['y'])
                elif t == "click":
                    b = btn_map.get(d['button'], mouse.Button.left)
                    self.mouse.position = (d['x'], d['y'])
                    self.mouse.press(b) if d['pressed'] else self.mouse.release(b)
                elif t == "scroll": self.mouse.scroll(d['dx'], d['dy'])
                elif t in ["key_press", "key_release"]:
                    k = keyboard.KeyCode.from_vk(d['vk']) if 'vk' in d else (getattr(keyboard.Key, d['key'].split(".")[1], None) if "Key." in d['key'] else d['key'])
                    if k:
                        if k == keyboard.Key.esc and t == "key_release": continue
                        self.kb.press(k) if t == "key_press" else self.kb.release(k)
            except: pass
        self.playing = False

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("AutoFlow Pro")
        self.geometry("880x620")
        
        self.recorder = ActionRecorder()
        self.player = ActionPlayer()
        self.macros = self.load_macros()
        
        # 记录当前主题状态，防止重复刷新闪烁
        self.current_theme_is_light = None 

        self.setup_ui()
        self.refresh_list()
        
        # 启动双线程：一个跑定时任务，一个跑主题监控
        threading.Thread(target=self.scheduler, daemon=True).start()
        threading.Thread(target=self.theme_watcher, daemon=True).start()

    def setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # --- Top ---
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 10))
        top.grid_columnconfigure(0, weight=1)

        self.btn_rec = ctk.CTkButton(top, text="●  开始录制 (ESC停止)", command=self.start_rec, 
                                     font=("Microsoft YaHei UI", 13, "bold"), height=42, corner_radius=6,
                                     fg_color=("#d32f2f", "#c62828"), hover_color=("#b71c1c", "#b71c1c"), text_color="white")
        self.btn_rec.grid(row=0, column=0, sticky="ew", padx=(0, 20))
        
        self.lbl_time = ctk.CTkLabel(top, text="--:--:--", font=("Segoe UI", 26), text_color=("gray20", "#e0e0e0"))
        self.lbl_time.grid(row=0, column=1)

        # --- List Area ---
        # 容器 Frame：背景色设为透明，完全由 Treeview 填充
        self.list_container = ctk.CTkFrame(self, corner_radius=8) 
        self.list_container.grid(row=1, column=0, sticky="nsew", padx=20, pady=5)
        
        self.scroll = ctk.CTkScrollbar(self.list_container, orientation="vertical")
        self.scroll.pack(side="right", fill="y", padx=2, pady=2)

        cols = ("name", "schedule", "loop", "speed", "count")
        self.tree = ttk.Treeview(self.list_container, columns=cols, show="headings", yscrollcommand=self.scroll.set, selectmode="browse")
        self.scroll.configure(command=self.tree.yview)
        
        self.tree.heading("name", text="  脚本名称", anchor="w"); self.tree.column("name", width=280, anchor="w")
        self.tree.heading("schedule", text="⏰ 定时", anchor="center"); self.tree.column("schedule", width=100, anchor="center")
        self.tree.heading("loop", text="🔄 循环", anchor="center"); self.tree.column("loop", width=80, anchor="center")
        self.tree.heading("speed", text="⚡ 倍速", anchor="center"); self.tree.column("speed", width=80, anchor="center")
        self.tree.heading("count", text="👣 步骤", anchor="center"); self.tree.column("count", width=80, anchor="center")
        
        self.tree.pack(side="left", fill="both", expand=True, padx=2, pady=2)

        # 首次强制应用主题
        self.apply_theme_colors(self.check_windows_theme_is_light())

        # --- Bottom ---
        bot = ctk.CTkFrame(self, fg_color="transparent")
        bot.grid(row=2, column=0, sticky="ew", padx=20, pady=20)
        for i in range(6): bot.grid_columnconfigure(i, weight=1)

        b_sty = {"height": 38, "corner_radius": 6, "font": ("Microsoft YaHei UI", 11)}
        action_btn_color = ("#e0e0e0", "#37474f")
        text_col = ("black", "white")
        
        ctk.CTkButton(bot, text="▶  播 放", command=self.play_sel, 
                     fg_color=("#4caf50", "#2e7d32"), hover_color=("#388e3c", "#1b5e20"), text_color="white", 
                     **b_sty).grid(row=0, column=0, padx=4, sticky="ew")
        
        btns = [("⏰ 定时", self.set_sched), ("🔄 循环", self.set_loop), ("⚡ 倍速", self.set_speed)]
        for idx, (txt, cmd) in enumerate(btns):
            ctk.CTkButton(bot, text=txt, command=cmd, fg_color=action_btn_color, text_color=text_col, hover_color=("gray85", "#455a64"), **b_sty).grid(row=0, column=idx+1, padx=4, sticky="ew")
            
        ctk.CTkButton(bot, text="✎ 重命名", command=self.rename, fg_color=action_btn_color, text_color=text_col, hover_color=("gray85", "#455a64"), **b_sty).grid(row=0, column=4, padx=4, sticky="ew")
        ctk.CTkButton(bot, text="🗑 删除", command=self.del_mac, fg_color=("#ffcdd2", "#c62828"), text_color=("#b71c1c", "white"), hover_color=("#ef9a9a", "#b71c1c"), **b_sty).grid(row=0, column=5, padx=4, sticky="ew")

        self.lbl_st = ctk.CTkLabel(self, text="就绪", text_color="gray")
        self.lbl_st.grid(row=3, column=0, pady=(0,5))

    # --- 核心黑科技：Windows 主题检测与应用 ---
    def check_windows_theme_is_light(self):
        """直接读取注册表，判断 Windows 是否为浅色模式"""
        try:
            registry = winreg.ConnectRegistry(None, winreg.HKEY_CURRENT_USER)
            key = winreg.OpenKey(registry, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return value == 1
        except:
            return True # 默认浅色

    def apply_theme_colors(self, is_light):
        """给 Treeview 强行刷漆"""
        style = ttk.Style()
        style.theme_use("clam")
        
        if is_light:
            # 白天模式
            bg = "white"; fg = "#202020"; field = "white"; header_bg = "#f3f3f3"; header_fg = "black"; sel = "#0078d4"
            self.list_container.configure(fg_color="#f0f0f0") # 边框色
        else:
            # 黑夜模式 (这才是您要的！)
            bg = "#2b2b2b"; fg = "#ffffff"; field = "#2b2b2b"; header_bg = "#1f1f1f"; header_fg = "#dddddd"; sel = "#1976d2"
            self.list_container.configure(fg_color="#2b2b2b") # 边框色
        
        # 强制覆盖 Treeview 的所有颜色属性
        style.configure("Treeview", 
                        background=bg, foreground=fg, fieldbackground=field, 
                        rowheight=35, font=("Microsoft YaHei UI", 11), borderwidth=0)
        style.configure("Treeview.Heading", 
                        background=header_bg, foreground=header_fg, 
                        font=("Microsoft YaHei UI", 11, "bold"), borderwidth=0)
        style.map("Treeview", background=[("selected", sel)], foreground=[("selected", "white")])
        
        # 记录当前状态
        self.current_theme_is_light = is_light

    def theme_watcher(self):
        """后台线程：每秒检查一次系统主题有没有变"""
        while True:
            is_light = self.check_windows_theme_is_light()
            if is_light != self.current_theme_is_light:
                # 主题变了，在主线程更新 UI
                self.after(0, lambda x=is_light: self.apply_theme_colors(x))
            time.sleep(1.5)

    def ask_input(self, title, prompt):
        return ctk.CTkInputDialog(text=prompt, title=title).get_input()

    # --- 逻辑 (无变化) ---
    def scheduler(self):
        last = ""
        while True:
            now = datetime.datetime.now().strftime("%H:%M:%S")
            if now != last:
                last = now; self.lbl_time.configure(text=now)
                for n, d in self.macros.items():
                    if d.get('schedule') == now:
                        if not self.recorder.recording and not self.player.playing:
                            self.after(0, lambda x=n: self.play_macro(x))
            time.sleep(0.5)

    def start_rec(self):
        self.iconify(); self.recorder.start()
        threading.Thread(target=self.wait_rec, daemon=True).start()

    def wait_rec(self):
        while self.recorder.recording: time.sleep(0.01)
        self.after(0, self.finish_rec)

    def finish_rec(self):
        self.recorder.stop(); self.deiconify()
        evs = [e for e in self.recorder.events if not (e['type']=='key_release' and e['data'].get('key')=='Key.esc')]
        if not evs: return
        name = self.ask_input("保存脚本", f"录制了 {len(evs)} 步，请输入名称：")
        if name:
            if name in self.macros and not messagebox.askyesno("覆盖", "名称重复，是否覆盖？"): return
            self.macros[name] = {"schedule": "", "loop": 1, "speed": 1.0, "events": evs}
            self.save_macros(); self.refresh_list()

    def play_sel(self):
        s = self.tree.selection()
        if s: self.play_macro(str(self.tree.item(s[0])['values'][0]))

    def play_macro(self, name):
        if name not in self.macros: return
        d = self.macros[name]
        self.lbl_st.configure(text=f"运行中: {name}", text_color=("#1976d2", "#64b5f6"))
        threading.Thread(target=self.run_thread, args=(name, d.get('loop',1), d.get('speed',1.0))).start()

    def run_thread(self, name, loop, speed):
        self.stop_play = False
        l = keyboard.Listener(on_release=lambda k: setattr(self, 'stop_play', True) if k==keyboard.Key.esc else None)
        l.start()
        for i in range(loop):
            if self.stop_play: break
            self.after(0, lambda x=i: self.lbl_st.configure(text=f"运行: {name} ({x+1}/{loop})  倍速:{speed}x"))
            self.player.play(self.macros[name]['events'], speed)
            time.sleep(0.1)
        l.stop(); self.player.playing = False
        self.after(0, lambda: self.lbl_st.configure(text="就绪", text_color="gray"))

    def set_sched(self):
        s = self.tree.selection()
        if not s: return
        n = str(self.tree.item(s[0])['values'][0])
        val = self.ask_input("设置定时", "输入时间 (HH:MM:SS):")
        if val is not None: self.macros[n]['schedule'] = val if val.strip() else ""; self.save_macros(); self.refresh_list()

    def set_loop(self):
        s = self.tree.selection(); 
        if not s: return
        n = str(self.tree.item(s[0])['values'][0])
        val = self.ask_input("循环次数", "输入整数:")
        if val and val.isdigit(): self.macros[n]['loop'] = int(val); self.save_macros(); self.refresh_list()

    def set_speed(self):
        s = self.tree.selection(); 
        if not s: return
        n = str(self.tree.item(s[0])['values'][0])
        val = self.ask_input("播放倍速", "输入倍率 (如 2.0):")
        if val: 
            try: self.macros[n]['speed'] = float(val)
            except: pass
            self.save_macros(); self.refresh_list()

    def rename(self):
        s = self.tree.selection(); 
        if not s: return
        old = str(self.tree.item(s[0])['values'][0])
        new = self.ask_input("重命名", "新名称:")
        if new and new != old: self.macros[new] = self.macros.pop(old); self.save_macros(); self.refresh_list()

    def del_mac(self):
        s = self.tree.selection()
        if s and messagebox.askyesno("删除", "确定删除？"): del self.macros[str(self.tree.item(s[0])['values'][0])]; self.save_macros(); self.refresh_list()

    def refresh_list(self):
        for i in self.tree.get_children(): self.tree.delete(i)
        for n, d in self.macros.items():
            sp = d.get('speed', 1.0)
            self.tree.insert("", "end", values=(n, d.get('schedule',''), d.get('loop',1), f"{sp}x" if sp>0 else "MAX", len(d['events'])))

    def load_macros(self): return json.load(open(DATA_FILE, 'r', encoding='utf-8')) if os.path.exists(DATA_FILE) else {}
    def save_macros(self): json.dump(self.macros, open(DATA_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

if __name__ == "__main__":
    app = App()
    app.mainloop()