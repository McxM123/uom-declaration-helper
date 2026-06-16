import base64
import io
import json
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from PIL import Image, ImageTk

from src.config_manager import ConfigManager
from src.db import UserDB
from src.network import UoMClient
from src.apply_service import ApplyService
from src.logger import get_logger

logger = get_logger()


def _format_area(row: dict) -> str:
    """申请区域显示：优先用 remarkQtxx（新记录，反解 spcName+坐标），fallback 到 airportSpcName（旧记录）。"""
    rq = (row.get("_remarkQtxx") or "").strip()
    if rq:
        return rq
    return row.get("airportSpcName") or "未指定空域"


class UoMGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("UoM 快速申报系统")
        self.root.geometry("900x700")
        self.cfg = ConfigManager()
        self.db = UserDB()
        self.client = UoMClient(self.cfg)
        # 把 GUI 的 _log 注入 service，service 内的诊断信息也能显示在右侧日志框
        self.apply_service = ApplyService(self.client, self.cfg, log_callback=self._log)
        # 用户参数持久化（飞行高度/空域/批量跨度/批量时段等）
        from src.user_settings import UserSettings
        self.settings = UserSettings()
        self.captcha_uuid = ""
        self._current_user_phone = None
        self._current_user_name = None
        self._login_state = "unknown"  # unknown / online / offline / none
        self._spaces_data = []  # 存空域字典列表（与 cmb_space 一一对应）
        self._build_ui()
        self._load_users()
        self.root.after(800, self._verify_login_real)

    def _build_ui(self):
        self._build_status_bar()

        # 未登录提示条（默认隐藏，登录后显示/隐藏由 _update_status 控制）
        self._login_banner = ttk.Frame(self.root)
        ttk.Label(
            self._login_banner, text="⚠ 您尚未登录，请先登录后再提交申报。",
            foreground="white", background="#D9534F", font=("", 10, "bold")
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10, pady=6)
        ttk.Button(self._login_banner, text="立即登录", command=self._open_login_popup).pack(side=tk.RIGHT, padx=10, pady=2)
        self._login_banner.pack_forget()  # 登录状态下隐藏

        # 主 Notebook：只放申报（高级设置走弹窗，登录走弹窗）
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 10))

        self.tab_apply = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_apply, text="  申报中心  ")

        self._build_apply_tab()
        # _build_config_tab 不再在启动时构造，等弹窗打开时再构造

        # 日志区
        self.log_text = scrolledtext.ScrolledText(self.root, height=8, state=tk.DISABLED)
        self.log_text.pack(fill=tk.X, padx=10, pady=(0, 10))

        # 主题/样式
        self._setup_styles()

        self._update_status()

        # 启动时自动刷新一次申请记录（避免手动点击「刷新列表」）
        if self._current_user_phone:
            self._load_apply_list()

    def _build_status_bar(self):
        bar = ttk.Frame(self.root)
        bar.pack(fill=tk.X, padx=10, pady=(10, 0))
        ttk.Label(bar, text="当前用户:", font=("", 10, "bold")).pack(side=tk.LEFT, padx=(0, 5))
        self.lbl_status_user = ttk.Label(bar, text="未登录", foreground="red", font=("", 10, "bold"))
        self.lbl_status_user.pack(side=tk.LEFT, padx=(0, 20))
        ttk.Label(bar, text="状态:", font=("", 10, "bold")).pack(side=tk.LEFT, padx=(0, 5))
        self.lbl_status_state = ttk.Label(bar, text="● 未登录", foreground="red", font=("", 10, "bold"))
        self.lbl_status_state.pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(bar, text="刷新登录状态", command=self._verify_login_real_async).pack(side=tk.LEFT)
        self.lbl_verify_detail = ttk.Label(bar, text="", foreground="gray")
        self.lbl_verify_detail.pack(side=tk.LEFT, padx=(10, 0))
        # 右侧：登录入口 + 高级设置
        ttk.Button(bar, text="🔑 登录/切换", command=self._open_login_popup).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(bar, text="⚙ 高级设置", command=self._open_advanced_popup).pack(side=tk.RIGHT, padx=(5, 0))

    def _verify_login_real(self) -> bool:
        """真实验证当前 token 是否有效：调用 planInfo/list（与 GUI 业务链路完全一致）。"""
        if not self._current_user_phone or not self.client._token:
            self._login_state = "none"
            self._update_status()
            return False
        try:
            data = self.client.query_applies()
            ok = isinstance(data, dict) and data.get("code") == 200
            if ok:
                self._login_state = "online"
                count = len(data.get("rows", []) or [])
                self._last_verify_msg = f"已验证 · {count} 条记录可访问"
            else:
                self._login_state = "offline"
                msg = data.get("msg", "未知错误") if isinstance(data, dict) else "响应异常"
                self._last_verify_msg = f"验证失败 · {msg}"
            self._update_status()
            return ok
        except Exception as e:
            self._login_state = "offline"
            self._last_verify_msg = f"验证异常 · {str(e)[:60]}"
            self._update_status()
            return False

    def _verify_login_real_async(self):
        self.lbl_verify_detail.configure(text="正在验证...", foreground="gray")
        self.root.update_idletasks()

        def worker():
            ok = self._verify_login_real()
            self.root.after(0, lambda: self._log(
                f"登录状态验证: {'真实有效' if ok else '已失效'}"))

        import threading
        threading.Thread(target=worker, daemon=True).start()

    def _update_status(self):
        if self._current_user_phone and self._current_user_name:
            display = f"{self._current_user_name} ({self._current_user_phone})"
            self.lbl_status_user.configure(text=display, foreground="green")
        else:
            self.lbl_status_user.configure(text="未登录", foreground="red")
            self.lbl_status_state.configure(text="● 未登录", foreground="red")
            self.root.title("UoM 快速申报系统")
            self.lbl_verify_detail.configure(text="")
            self._show_login_banner(True)
            self._refresh_apply_user_label()
            return

        # 已登录：隐藏红色提示条
        self._show_login_banner(False)

        # 三态显示
        if self._login_state == "online":
            self.lbl_status_state.configure(text="● 已登录（已验证）", foreground="green")
            self.root.title("UoM 快速申报系统 - " + display)
        elif self._login_state == "offline":
            self.lbl_status_state.configure(text="● 登录已失效", foreground="orange")
            self.root.title("UoM 快速申报系统 - " + display + " [失效]")
        else:  # unknown
            self.lbl_status_state.configure(text="● 验证中...", foreground="gray")
            self.root.title("UoM 快速申报系统 - " + display)

        detail = getattr(self, "_last_verify_msg", "")
        if detail and self._login_state != "unknown":
            color = "green" if self._login_state == "online" else "red"
            self.lbl_verify_detail.configure(text=detail, foreground=color)
        elif self._login_state == "unknown":
            self.lbl_verify_detail.configure(text="正在验证 token...", foreground="gray")
        self._refresh_apply_user_label()

    def _refresh_apply_user_label(self):
        if hasattr(self, "lbl_apply_user"):
            if self._current_user_phone and self._current_user_name:
                self.lbl_apply_user.configure(
                    text=f"当前操作用户: {self._current_user_name} ({self._current_user_phone})",
                    foreground="green"
                )
                if hasattr(self, "driver_info_var"):
                    self.driver_info_var.set(f"{self._current_user_name} ({self._current_user_phone})")
            else:
                self.lbl_apply_user.configure(text="当前操作用户: 未登录", foreground="red")
                if hasattr(self, "driver_info_var"):
                    self.driver_info_var.set("未登录")

    def _open_login_popup(self):
        """登录/切换用户弹窗（按需打开，不占主页面）"""
        if getattr(self, "_login_win", None) is not None and self._login_win.winfo_exists():
            self._login_win.lift()
            self._login_win.focus_force()
            return
        win = tk.Toplevel(self.root)
        win.title("登录 / 切换用户")
        win.geometry("440x320")
        win.transient(self.root)
        win.grab_set()
        self._login_win = win

        frame = ttk.LabelFrame(win, text="手机号登录")
        frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        ttk.Label(frame, text="手机号:").grid(row=0, column=0, sticky=tk.W, padx=5, pady=5)
        self.entry_phone = ttk.Entry(frame, width=20)
        self.entry_phone.grid(row=0, column=1, sticky=tk.W, padx=5, pady=5)

        ttk.Label(frame, text="图形验证码:").grid(row=1, column=0, sticky=tk.W, padx=5, pady=5)
        self.lbl_captcha = ttk.Label(frame)
        self.lbl_captcha.grid(row=1, column=1, padx=5, pady=5)
        ttk.Button(frame, text="刷新验证码", command=self._refresh_captcha).grid(row=1, column=2, padx=5, pady=5)

        ttk.Label(frame, text="验证码值:").grid(row=2, column=0, sticky=tk.W, padx=5, pady=5)
        self.entry_icode = ttk.Entry(frame, width=10)
        self.entry_icode.grid(row=2, column=1, sticky=tk.W, padx=5, pady=5)
        ttk.Button(frame, text="发送短信", command=self._send_sms).grid(row=2, column=2, padx=5, pady=5)

        ttk.Label(frame, text="短信验证码:").grid(row=3, column=0, sticky=tk.W, padx=5, pady=5)
        self.entry_sms = ttk.Entry(frame, width=10)
        self.entry_sms.grid(row=3, column=1, sticky=tk.W, padx=5, pady=5)
        ttk.Button(frame, text="登录", command=self._do_login).grid(row=3, column=2, padx=5, pady=5)

        ttk.Separator(frame, orient=tk.HORIZONTAL).grid(row=4, column=0, columnspan=3, sticky="ew", padx=5, pady=8)

        ttk.Label(frame, text="已存用户:").grid(row=5, column=0, sticky=tk.W, padx=5, pady=5)
        self.cmb_users = ttk.Combobox(frame, width=25, state="readonly")
        self.cmb_users.grid(row=5, column=1, sticky=tk.W, padx=5, pady=5)
        ttk.Button(frame, text="切换用户", command=self._switch_user).grid(row=5, column=2, padx=5, pady=5)

        # 弹窗关闭时清空引用
        win.protocol("WM_DELETE_WINDOW", lambda: self._on_login_popup_close())

        # ★ 关键：创建 cmb_users 后必须填充用户列表
        self._load_users()

    def _on_login_popup_close(self):
        if getattr(self, "_login_win", None) is not None:
            self._login_win.destroy()
        self._login_win = None
        # 弹窗里的控件全部失效，删除引用以便下次重新创建
        for attr in ("cmb_users", "entry_phone", "entry_icode", "entry_sms", "lbl_captcha", "captcha_img"):
            if hasattr(self, attr):
                try:
                    delattr(self, attr)
                except Exception:
                    pass
        # 切回主界面后刷新一次用户列表
        self._load_users()

    def _build_apply_tab(self):
        self._apply_notebook = ttk.Notebook(self.tab_apply)
        self._apply_notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.tab_apply_list = ttk.Frame(self._apply_notebook)
        self.tab_apply_form = ttk.Frame(self._apply_notebook)
        self._apply_notebook.add(self.tab_apply_list, text="  申请记录  ")
        self._apply_notebook.add(self.tab_apply_form, text="  新建申请  ")

        self._build_apply_list_tab()
        self._build_apply_form_tab()

    def _build_apply_list_tab(self):
        top_bar = ttk.Frame(self.tab_apply_list)
        top_bar.pack(fill=tk.X, padx=5, pady=5)
        ttk.Button(top_bar, text="🔄 刷新列表", command=self._load_apply_list).pack(side=tk.LEFT, padx=5)
        self.lbl_list_status = ttk.Label(top_bar, text="", foreground="gray")
        self.lbl_list_status.pack(side=tk.LEFT, padx=10)
        ttk.Label(top_bar, text="（点击「操作」列里的文字可执行撤回/删除）",
                  foreground="gray", font=("", 9)).pack(side=tk.RIGHT, padx=10)

        cols = ("planId", "applyTime", "planType", "taskType", "flyTime", "applySts", "area", "action")
        self.apply_tree = ttk.Treeview(self.tab_apply_list, columns=cols, show="headings", height=15)
        self.apply_tree.heading("planId", text="活动编号")
        self.apply_tree.heading("applyTime", text="申请时间")
        self.apply_tree.heading("planType", text="活动类型")
        self.apply_tree.heading("taskType", text="任务性质")
        self.apply_tree.heading("flyTime", text="预计飞行时间")
        self.apply_tree.heading("applySts", text="状态")
        self.apply_tree.heading("area", text="申请区域")
        self.apply_tree.heading("action", text="操作")
        self.apply_tree.column("planId", width=80, anchor=tk.CENTER)
        self.apply_tree.column("applyTime", width=140, anchor=tk.CENTER)
        self.apply_tree.column("planType", width=100, anchor=tk.CENTER)
        self.apply_tree.column("taskType", width=80, anchor=tk.CENTER)
        self.apply_tree.column("flyTime", width=200, anchor=tk.CENTER)
        self.apply_tree.column("applySts", width=110, anchor=tk.CENTER)
        self.apply_tree.column("area", width=200, anchor=tk.W)
        self.apply_tree.column("action", width=150, anchor=tk.CENTER)

        scrollbar = ttk.Scrollbar(self.tab_apply_list, orient=tk.VERTICAL, command=self.apply_tree.yview)
        self.apply_tree.configure(yscrollcommand=scrollbar.set)
        self.apply_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(5, 0), pady=5)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, pady=5, padx=(0, 5))
        # 状态颜色 tag 在 _setup_styles 里统一设置（_load_apply_list 会按行应用 date_odd/date_even 背景色）

        # 操作列 cell 内点击：定位行 + 计算文字位置触发撤回/删除
        self.apply_tree.bind("<Button-1>", self._on_apply_tree_click)
        # 保存每个 iid 对应的原始数据，便于回调取 planId / 状态
        self._apply_row_data = {}

    def _build_apply_form_tab(self):
        canvas = tk.Canvas(self.tab_apply_form)
        scrollbar = ttk.Scrollbar(self.tab_apply_form, orient=tk.VERTICAL, command=canvas.yview)
        scroll_frame = ttk.Frame(canvas)
        scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=scroll_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, pady=5)

        self.lbl_apply_user = ttk.Label(scroll_frame, text="当前操作用户: 未登录", foreground="red", font=("", 10, "bold"))
        self.lbl_apply_user.pack(fill=tk.X, padx=10, pady=(5, 10))

        batch_frame = ttk.LabelFrame(scroll_frame, text="一键批量申报  【核心功能：一次提交多天申报】")
        batch_frame.pack(fill=tk.X, padx=10, pady=5)

        min_d = datetime.now().date() + timedelta(days=2)
        max_d = datetime.now().date() + timedelta(days=7)
        # 起始日期永远是 today+2（用户要求"日期跟着现在的时间来"）
        # 跨度从 settings 恢复（1~6 天）；结束日期 = 起始 + 跨度 - 1
        batch_span = max(1, min(6, int(self.settings.get("batch_date_span", 6))))
        batch_end_default = min_d + timedelta(days=batch_span - 1)

        row0 = ttk.Frame(batch_frame)
        row0.pack(fill=tk.X, padx=10, pady=4)
        ttk.Label(row0, text="* 起始日期").pack(side=tk.LEFT)
        self.batch_start_date = ttk.Combobox(row0, values=[(min_d + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6)], state="readonly", width=12)
        self.batch_start_date.set(min_d.strftime("%Y-%m-%d"))
        self.batch_start_date.pack(side=tk.LEFT, padx=5)
        ttk.Label(row0, text="~").pack(side=tk.LEFT)
        ttk.Label(row0, text="* 结束日期").pack(side=tk.LEFT, padx=(10, 0))
        self.batch_end_date = ttk.Combobox(row0, values=[(min_d + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6)], state="readonly", width=12)
        self.batch_end_date.set(batch_end_default.strftime("%Y-%m-%d"))
        self.batch_end_date.pack(side=tk.LEFT, padx=5)
        # 起始/结束日期变化时持久化跨度（按"开始到结束的天数"）
        def _on_batch_date_change(event=None):
            try:
                s = datetime.strptime(self.batch_start_date.get(), "%Y-%m-%d").date()
                e = datetime.strptime(self.batch_end_date.get(), "%Y-%m-%d").date()
                span = (e - s).days + 1
                self._save_setting("batch_date_span", max(1, min(6, span)))
            except Exception:
                pass
        self.batch_start_date.bind("<<ComboboxSelected>>", _on_batch_date_change)
        self.batch_end_date.bind("<<ComboboxSelected>>", _on_batch_date_change)

        row1 = ttk.Frame(batch_frame)
        row1.pack(fill=tk.X, padx=10, pady=4)
        ttk.Label(row1, text="* 每天开始时间").pack(side=tk.LEFT)
        self.batch_begin_hour = ttk.Spinbox(row1, from_=0, to=23, width=4, format="%02.0f", wrap=True)
        self.batch_begin_hour.set(f"{int(self.settings.get('batch_begin_hour', 8)):02d}")
        self.batch_begin_hour.pack(side=tk.LEFT, padx=2)
        ttk.Label(row1, text="时").pack(side=tk.LEFT)
        self.batch_begin_min = ttk.Spinbox(row1, from_=0, to=59, width=4, format="%02.0f", wrap=True)
        self.batch_begin_min.set(f"{int(self.settings.get('batch_begin_min', 0)):02d}")
        self.batch_begin_min.pack(side=tk.LEFT, padx=2)
        ttk.Label(row1, text="分").pack(side=tk.LEFT)

        ttk.Label(row1, text="  * 每天结束时间").pack(side=tk.LEFT, padx=(15, 0))
        self.batch_end_hour = ttk.Spinbox(row1, from_=0, to=23, width=4, format="%02.0f", wrap=True)
        self.batch_end_hour.set(f"{int(self.settings.get('batch_end_hour', 20)):02d}")
        self.batch_end_hour.pack(side=tk.LEFT, padx=2)
        ttk.Label(row1, text="时").pack(side=tk.LEFT)
        self.batch_end_min = ttk.Spinbox(row1, from_=0, to=59, width=4, format="%02.0f", wrap=True)
        self.batch_end_min.set(f"{int(self.settings.get('batch_end_min', 0)):02d}")
        self.batch_end_min.pack(side=tk.LEFT, padx=2)
        ttk.Label(row1, text="分").pack(side=tk.LEFT)

        # 批量时段变化时持久化
        for attr, key in (("batch_begin_hour", "batch_begin_hour"),
                          ("batch_begin_min", "batch_begin_min"),
                          ("batch_end_hour", "batch_end_hour"),
                          ("batch_end_min", "batch_end_min")):
            widget = getattr(self, attr)
            widget.bind("<FocusOut>", lambda e, k=key, w=widget: self._save_setting(k, int(w.get() or 0)))

        ttk.Label(batch_frame, text=f"可选日期范围: {min_d} ~ {max_d}", foreground="gray").pack(fill=tk.X, padx=10, pady=2)

        btn_row = ttk.Frame(batch_frame)
        btn_row.pack(fill=tk.X, padx=10, pady=8)
        ttk.Button(btn_row, text="一键批量申报", command=self._batch_submit).pack(side=tk.LEFT, padx=5)
        self.lbl_batch_status = ttk.Label(btn_row, text="", foreground="gray")
        self.lbl_batch_status.pack(side=tk.LEFT, padx=10)

        ttk.Separator(scroll_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=10, pady=10)

        single_frame = ttk.LabelFrame(scroll_frame, text="单次申报  【手动填写单天申报】")
        single_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(single_frame, text="* 飞行活动类型", foreground="black").grid(row=0, column=0, sticky=tk.W, padx=10, pady=6)
        self.cmb_plan_type = ttk.Combobox(single_frame, values=["一般飞行活动"], state="readonly", width=20)
        self.cmb_plan_type.set("一般飞行活动")
        self.cmb_plan_type.grid(row=0, column=1, sticky=tk.W, padx=10, pady=6)

        ttk.Label(single_frame, text="* 任务性质", foreground="black").grid(row=1, column=0, sticky=tk.W, padx=10, pady=6)
        self.cmb_task_type = ttk.Combobox(single_frame, values=["个人娱乐"], state="readonly", width=20)
        self.cmb_task_type.set("个人娱乐")
        self.cmb_task_type.grid(row=1, column=1, sticky=tk.W, padx=10, pady=6)

        time_frame = ttk.Frame(single_frame)
        time_frame.grid(row=2, column=0, columnspan=2, sticky=tk.W, padx=10, pady=6)
        ttk.Label(time_frame, text="* 预计开始时间").pack(side=tk.LEFT)
        self.entry_begin_date = ttk.Combobox(time_frame, values=[(min_d + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6)], state="readonly", width=12)
        # 单次开始日期永远是 today+2（用户要求"日期跟着现在的时间来"）
        self.entry_begin_date.set(min_d.strftime("%Y-%m-%d"))
        self.entry_begin_date.pack(side=tk.LEFT, padx=5)
        self.entry_begin_hour = ttk.Spinbox(time_frame, from_=0, to=23, width=4, format="%02.0f", wrap=True)
        self.entry_begin_hour.set(f"{int(self.settings.get('single_begin_hour', 8)):02d}")
        self.entry_begin_hour.pack(side=tk.LEFT, padx=2)
        ttk.Label(time_frame, text="时").pack(side=tk.LEFT)
        self.entry_begin_min = ttk.Spinbox(time_frame, from_=0, to=59, width=4, format="%02.0f", wrap=True)
        self.entry_begin_min.set(f"{int(self.settings.get('single_begin_min', 0)):02d}")
        self.entry_begin_min.pack(side=tk.LEFT, padx=2)
        ttk.Label(time_frame, text="分").pack(side=tk.LEFT)

        time_frame2 = ttk.Frame(single_frame)
        time_frame2.grid(row=3, column=0, columnspan=2, sticky=tk.W, padx=10, pady=6)
        ttk.Label(time_frame2, text="* 预计结束时间").pack(side=tk.LEFT)
        self.entry_end_date = ttk.Combobox(time_frame2, values=[(min_d + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6)], state="readonly", width=12)
        # 单次结束日期永远是 today+2（用户要求"日期跟着现在的时间来"）
        self.entry_end_date.set(min_d.strftime("%Y-%m-%d"))
        self.entry_end_date.pack(side=tk.LEFT, padx=5)
        self.entry_end_hour = ttk.Spinbox(time_frame2, from_=0, to=23, width=4, format="%02.0f", wrap=True)
        self.entry_end_hour.set(f"{int(self.settings.get('single_end_hour', 20)):02d}")
        self.entry_end_hour.pack(side=tk.LEFT, padx=2)
        ttk.Label(time_frame2, text="时").pack(side=tk.LEFT)
        self.entry_end_min = ttk.Spinbox(time_frame2, from_=0, to=59, width=4, format="%02.0f", wrap=True)
        self.entry_end_min.set(f"{int(self.settings.get('single_end_min', 0)):02d}")
        self.entry_end_min.pack(side=tk.LEFT, padx=2)
        ttk.Label(time_frame2, text="分").pack(side=tk.LEFT)

        # 单次时段变化时持久化
        for attr, key in (("entry_begin_hour", "single_begin_hour"),
                          ("entry_begin_min", "single_begin_min"),
                          ("entry_end_hour", "single_end_hour"),
                          ("entry_end_min", "single_end_min")):
            widget = getattr(self, attr)
            widget.bind("<FocusOut>", lambda e, k=key, w=widget: self._save_setting(k, int(w.get() or 0)))

        ttk.Label(single_frame, text=f"可选日期范围: {min_d} ~ {max_d}", foreground="gray").grid(row=4, column=0, columnspan=2, sticky=tk.W, padx=10, pady=2)

        ttk.Label(single_frame, text="* 最大飞行高度").grid(row=5, column=0, sticky=tk.W, padx=10, pady=6)
        height_frame = ttk.Frame(single_frame)
        height_frame.grid(row=5, column=1, sticky=tk.W, padx=10, pady=6)
        self.entry_spc_top = ttk.Spinbox(height_frame, from_=10, to=500, width=6, increment=10, wrap=True)
        self.entry_spc_top.set(str(self.settings.get("spc_top", 120)))
        self.entry_spc_top.pack(side=tk.LEFT)
        ttk.Label(height_frame, text="米").pack(side=tk.LEFT, padx=5)
        # 飞行高度变化时持久化
        self.entry_spc_top.bind("<FocusOut>", lambda e: self._save_setting("spc_top", int(self.entry_spc_top.get() or 120)))
        self.entry_spc_top.bind("<<Increment>>", lambda e: self._save_setting("spc_top", int(self.entry_spc_top.get() or 120)))

        uav_frame = ttk.LabelFrame(scroll_frame, text="航空器信息")
        uav_frame.pack(fill=tk.X, padx=10, pady=5)
        self.uav_info_var = tk.StringVar(value="DJI Mini 4 Pro (UAS06355981) - 轻型")
        uav_inner = ttk.Frame(uav_frame)
        uav_inner.pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(uav_inner, text="* 航空器:", font=("", 10, "bold")).pack(side=tk.LEFT)
        ttk.Label(uav_inner, textvariable=self.uav_info_var, foreground="blue").pack(side=tk.LEFT, padx=10)

        driver_frame = ttk.LabelFrame(scroll_frame, text="操控员信息")
        driver_frame.pack(fill=tk.X, padx=10, pady=5)
        self.driver_info_var = tk.StringVar(value="未登录")
        driver_inner = ttk.Frame(driver_frame)
        driver_inner.pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(driver_inner, text="* 操控员:", font=("", 10, "bold")).pack(side=tk.LEFT)
        ttk.Label(driver_inner, textvariable=self.driver_info_var, foreground="blue").pack(side=tk.LEFT, padx=10)

        space_frame = ttk.LabelFrame(scroll_frame, text="飞行空域信息")
        space_frame.pack(fill=tk.X, padx=10, pady=5)
        space_inner = ttk.Frame(space_frame)
        space_inner.pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(space_inner, text="* 空域:", font=("", 10, "bold")).pack(side=tk.LEFT)
        # 改成下拉框：从 myspace/list 加载
        self.cmb_space = ttk.Combobox(space_inner, state="readonly", width=40)
        self.cmb_space.pack(side=tk.LEFT, padx=10)
        self._spaces_data = []  # 存完整空域字典列表（与下拉框显示一一对应）
        self.lbl_space_height = ttk.Label(space_inner, text="", foreground="blue")
        self.lbl_space_height.pack(side=tk.LEFT, padx=10)
        ttk.Button(space_inner, text="刷新空域", command=self._reload_spaces).pack(side=tk.LEFT, padx=5)
        self.cmb_space.bind("<<ComboboxSelected>>", lambda e: self._on_space_selected())

        submit_frame = ttk.Frame(scroll_frame)
        submit_frame.pack(fill=tk.X, padx=10, pady=15)
        ttk.Button(submit_frame, text="提交单次申报", command=self._submit_apply).pack(side=tk.LEFT, padx=5)
        ttk.Button(submit_frame, text="刷新申请记录", command=self._load_apply_list).pack(side=tk.LEFT, padx=5)

    def _open_advanced_popup(self):
        """高级设置弹窗（不显眼入口 + 醒目警告）"""
        if getattr(self, "_advanced_win", None) is not None and self._advanced_win.winfo_exists():
            self._advanced_win.lift()
            self._advanced_win.focus_force()
            return
        win = tk.Toplevel(self.root)
        win.title("⚙ 高级设置")
        win.geometry("620x540")
        win.transient(self.root)
        win.grab_set()
        self._advanced_win = win
        win.protocol("WM_DELETE_WINDOW", lambda: self._on_advanced_popup_close())

        # 醒目警告条
        warn = tk.Frame(win, bg="#F0AD4E")
        warn.pack(fill=tk.X)
        tk.Label(
            warn, text="⚠ 非专业人员请勿修改 · 错误修改会导致申报失败",
            fg="white", bg="#F0AD4E", font=("", 11, "bold"), padx=10, pady=8
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        body = ttk.Frame(win)
        body.pack(fill=tk.BOTH, expand=True)
        self._build_config_tab(body)

    def _on_advanced_popup_close(self):
        if getattr(self, "_advanced_win", None) is not None:
            self._advanced_win.destroy()
        self._advanced_win = None

    def _build_config_tab(self, parent: tk.Misc = None):
        if parent is None:
            parent = self.tab_config  # 兼容旧调用（实际上 _build_ui 不再调用此方法）
        canvas = tk.Canvas(parent)
        scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        scroll_frame = ttk.Frame(canvas)
        scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=scroll_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, pady=5)

        ttk.Label(scroll_frame, text="申报固定参数配置", font=("", 12, "bold")).pack(fill=tk.X, padx=10, pady=(10, 5))
        ttk.Label(scroll_frame, text="以下参数会自动填入每次申报中，无需每次手动修改", foreground="gray").pack(fill=tk.X, padx=10, pady=(0, 10))

        plan_frame = ttk.LabelFrame(scroll_frame, text="飞行活动参数")
        plan_frame.pack(fill=tk.X, padx=10, pady=5)
        plan_fields = [
            ("活动类型代码 (planType)", "11", "11=一般飞行活动"),
            ("任务性质代码 (taskType)", "8", "8=个人娱乐"),
            ("操作类型 (optType)", " ", "留空即可"),
            ("飞行类型 (flyType)", " ", "留空即可"),
            ("最大飞行高度 (spcTop)", "120", "单位：米"),
            ("最低飞行高度 (spcBottom)", "0", "单位：米"),
        ]
        self._config_entries = {}
        for i, (label, default, hint) in enumerate(plan_fields):
            ttk.Label(plan_frame, text=label).grid(row=i, column=0, sticky=tk.W, padx=10, pady=4)
            entry = ttk.Entry(plan_frame, width=30)
            entry.insert(0, default)
            entry.grid(row=i, column=1, sticky=tk.W, padx=10, pady=4)
            ttk.Label(plan_frame, text=hint, foreground="gray").grid(row=i, column=2, sticky=tk.W, padx=5, pady=4)
            key = label.split("(")[1].rstrip(")")
            self._config_entries[key] = entry

        time_frame = ttk.LabelFrame(scroll_frame, text="默认时间设置")
        time_frame.pack(fill=tk.X, padx=10, pady=5)
        time_fields = [
            ("默认提前天数", "2", "最早可预约第2天"),
            ("默认开始时间", "08:00", "格式 HH:MM"),
            ("默认结束时间", "20:00", "格式 HH:MM"),
        ]
        for i, (label, default, hint) in enumerate(time_fields):
            ttk.Label(time_frame, text=label).grid(row=i, column=0, sticky=tk.W, padx=10, pady=4)
            entry = ttk.Entry(time_frame, width=30)
            entry.insert(0, default)
            entry.grid(row=i, column=1, sticky=tk.W, padx=10, pady=4)
            ttk.Label(time_frame, text=hint, foreground="gray").grid(row=i, column=2, sticky=tk.W, padx=5, pady=4)
            key = label.replace("默认", "").strip()
            self._config_entries[key] = entry

        net_frame = ttk.LabelFrame(scroll_frame, text="网络设置")
        net_frame.pack(fill=tk.X, padx=10, pady=5)
        net_fields = [
            ("请求超时(秒)", "10", "单位：秒"),
            ("最大重试次数", "3", "失败后重试次数"),
            ("SSL验证", "false", "true/false"),
        ]
        for i, (label, default, hint) in enumerate(net_fields):
            ttk.Label(net_frame, text=label).grid(row=i, column=0, sticky=tk.W, padx=10, pady=4)
            entry = ttk.Entry(net_frame, width=30)
            entry.insert(0, default)
            entry.grid(row=i, column=1, sticky=tk.W, padx=10, pady=4)
            ttk.Label(net_frame, text=hint, foreground="gray").grid(row=i, column=2, sticky=tk.W, padx=5, pady=4)
            self._config_entries[label] = entry

        btn_frame = ttk.Frame(scroll_frame)
        btn_frame.pack(fill=tk.X, padx=10, pady=15)
        ttk.Button(btn_frame, text="保存配置", command=self._save_config).pack(side=tk.RIGHT, padx=10)

    def _log(self, msg: str):
        logger.info(msg)
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _save_setting(self, key: str, value):
        """GUI 控件触发：把单个字段写入 settings.json（用户参数持久化）。"""
        try:
            self.settings.set(key, value)
        except Exception as e:
            logger.warning(f"保存设置 {key} 失败: {e}")

    def _show_login_banner(self, show: bool):
        """未登录时显示顶部红色提示条；已登录时隐藏。"""
        if not hasattr(self, "_login_banner"):
            return
        if show:
            # 插在状态栏和主 Notebook 之间
            self._login_banner.pack(fill=tk.X, padx=10, pady=(0, 0), before=self.notebook)
        else:
            self._login_banner.pack_forget()

    def _setup_styles(self):
        """统一样式：字体、Treeview 颜色、行高、按钮风格。"""
        style = ttk.Style()
        try:
            # 在 Windows 上 'vista' 主题最接近原生观感
            style.theme_use("vista")
        except Exception:
            pass
        # 全局默认字体
        default_font = ("Microsoft YaHei UI", 10)
        style.configure(".", font=default_font)
        style.configure("TLabel", font=default_font)
        style.configure("TButton", font=default_font, padding=(8, 4))
        style.configure("TNotebook.Tab", font=(default_font[0], 10, "bold"), padding=(14, 6))
        # Treeview 行高 + 表头加粗
        style.configure("Treeview", rowheight=26, font=default_font)
        style.configure("Treeview.Heading", font=(default_font[0], 10, "bold"))
        # 状态颜色 tag
        style.map("Treeview", background=[("selected", "#3470B0")])

        if hasattr(self, "apply_tree"):
            t = self.apply_tree
            t.tag_configure("approved", foreground="#0B7A0B")          # 深绿
            t.tag_configure("rejected", foreground="#C0392B")          # 深红
            t.tag_configure("pending", foreground="#D68910")           # 琥珀
            t.tag_configure("no_approval", foreground="#1F6FB5")       # 蓝
            t.tag_configure("withdrawn", foreground="#8E44AD")         # 紫：已撤回
            t.tag_configure("draft", foreground="#7F7F7F")              # 灰
            # 同一天不同时段用浅色背景交错（date_hash 决定深/浅）
            t.tag_configure("date_odd", background="#F4F8FB")
            t.tag_configure("date_even", background="#FFFFFF")

    def _refresh_captcha(self):
        try:
            img_bytes, uuid_val = self.client.get_captcha()
            self.captcha_uuid = uuid_val
            image = Image.open(io.BytesIO(img_bytes))
            image = image.resize((120, 40), Image.LANCZOS)
            self.captcha_img = ImageTk.PhotoImage(image)
            self.lbl_captcha.configure(image=self.captcha_img)
            self._log("图形验证码已刷新")
        except Exception as e:
            messagebox.showerror("错误", f"获取验证码失败: {e}")

    def _send_sms(self):
        phone = self.entry_phone.get().strip()
        icode = self.entry_icode.get().strip()
        if not phone or not icode:
            messagebox.showwarning("提示", "请输入手机号和图形验证码")
            return
        if not self.captcha_uuid:
            messagebox.showwarning("提示", "请先点击刷新验证码")
            return
        try:
            ok, msg = self.client.send_sms(phone, icode, self.captcha_uuid)
            if ok:
                self._log("短信验证码已发送")
                messagebox.showinfo("提示", "短信已发送")
            else:
                self._log(f"发送短信失败: {msg}")
                messagebox.showerror("发送短信失败", msg)
        except Exception as e:
            messagebox.showerror("错误", f"发送短信异常: {e}")

    def _do_login(self):
        phone = self.entry_phone.get().strip()
        sms = self.entry_sms.get().strip()
        if not phone or not sms:
            messagebox.showwarning("提示", "请输入手机号和短信验证码")
            return
        try:
            import base64
            telephone_enc = base64.b64encode(base64.b64encode(phone.encode()).decode().encode()).decode()
            ok, result = self.client.login(telephone_enc, sms)
            if ok:
                token = result.get("token", "")
                self.client.set_token(token)
                user_info = self.client.get_user_info()
                self.db.save_user(phone, token, user_info=json.loads(json.dumps(user_info, ensure_ascii=False)), nickname=user_info.get("nickname", ""))
                self._current_user_phone = phone
                self._current_user_name = user_info.get("nickname", "")
                self.client.set_user_context(
                    username=result.get("username", phone),
                    user_id=user_info.get("userId", "")
                )
                try:
                    ticket = self.client.get_ticket()
                    self._log(f"获取ticket成功: {ticket[:8]}...")
                except Exception as e:
                    self._log(f"获取ticket失败: {e}")
                self._log(f"登录成功: {self._current_user_name} ({phone})")
                self._update_status()
                messagebox.showinfo("提示", "登录成功")
                self._load_users()
                self.root.after(500, self._load_apply_list)
                self.root.after(800, self._reload_spaces)
                self.root.after(1200, self._verify_login_real_async)
            else:
                msg = result.get("msg", "未知错误")
                self._log(f"登录失败: {msg}")
                messagebox.showerror("登录失败", msg)
        except Exception as e:
            messagebox.showerror("错误", f"登录异常: {e}")

    def _load_users(self):
        users = self.db.list_users()
        self._user_map = {f"{u['nickname']} ({u['phone']})": u["phone"] for u in users}
        # 弹窗没打开时 cmb_users 还不存在，跳过 widgets 操作
        if not hasattr(self, "cmb_users"):
            # 但仍然尝试自动登录首个用户
            if not self._current_user_phone and self._user_map:
                first_phone = list(self._user_map.values())[0]
                user = self.db.get_user(first_phone)
                if user:
                    self._current_user_phone = first_phone
                    self._current_user_name = user.get("nickname", "")
                    self.client.set_token(user["token"])
                    self._update_status()
            return
        self.cmb_users["values"] = list(self._user_map.keys())
        if self.cmb_users["values"]:
            if self._current_user_phone:
                for i, (k, v) in enumerate(self._user_map.items()):
                    if v == self._current_user_phone:
                        self.cmb_users.current(i)
                        return
            self.cmb_users.current(0)
            if not self._current_user_phone:
                first_phone = list(self._user_map.values())[0]
                user = self.db.get_user(first_phone)
                if user:
                    self._current_user_phone = first_phone
                self._current_user_name = user.get("nickname", "")
                self.client.set_token(user["token"])
                self._update_status()
                self.root.after(500, self._load_apply_list)
                self.root.after(800, self._reload_spaces)

    def _switch_user(self):
        key = self.cmb_users.get()
        phone = self._user_map.get(key)
        if not phone:
            return
        user = self.db.get_user(phone)
        if user:
            self.client.set_token(user["token"])
            info = user.get("user_info", {})
            self.client.set_user_context(
                username=info.get("name", phone),
                user_id=info.get("userId", "")
            )
            try:
                remote_info = self.client.get_user_info()
                self._current_user_phone = phone
                self._current_user_name = remote_info.get("nickname", user.get("nickname", ""))
                self._log(f"切换用户: {self._current_user_name} ({phone})")
                new_token = self.client._token or user["token"]
                self.db.save_user(phone, new_token, user_info=remote_info, nickname=self._current_user_name)
                self.client.set_user_context(
                    username=remote_info.get("name", phone),
                    user_id=remote_info.get("userId", "")
                )
                try:
                    self.client.get_ticket()
                except Exception:
                    pass
                self._update_status()
                self._load_apply_list()
                self.root.after(800, self._reload_spaces)
                self.root.after(1200, self._verify_login_real_async)
            except Exception as e:
                self._log(f"切换用户 token 刷新失败: {e}")
                messagebox.showerror("错误", f"token 无效，请重新登录: {e}")

    def _do_apply(self):
        self._submit_apply()

    def _get_current_user(self):
        # 弹窗未打开时 cmb_users 不存在，此时用 _current_user_phone 作为唯一真值源
        if not hasattr(self, "cmb_users") or not self.cmb_users.winfo_exists():
            phone = self._current_user_phone
            if not phone:
                return None, None
            user = self.db.get_user(phone)
            if not user:
                return None, None
            return phone, user
        key = self.cmb_users.get()
        phone = self._user_map.get(key) or self._current_user_phone
        if not phone:
            return None, None
        user = self.db.get_user(phone)
        if not user:
            return None, None
        self.client.set_token(user["token"])
        info = user.get("user_info", {})
        self.client.set_user_context(
            username=info.get("name", phone),
            user_id=info.get("userId", "")
        )
        if not self.client._ticket:
            try:
                self.client.get_ticket()
            except Exception:
                pass
        return phone, user

    def _load_apply_list(self):
        phone, user = self._get_current_user()
        if not user:
            self._log("请先登录后再查看申请记录")
            return
        try:
            items = self.apply_service.get_apply_list()
            for item in self.apply_tree.get_children():
                self.apply_tree.delete(item)
            self._apply_row_data = {}
            # 给日期编号，使"同一天不同时段"用同一种背景色，第二天换一种
            date_index = {}
            date_counter = 0
            for row in items:
                fly_time = f"{row['planBeg']} 至 {row['planEnd']}"
                sts = row["applySts"]
                # 状态 -> tag
                if sts == "已批准":
                    tag = "approved"
                elif sts == "不予批准":
                    tag = "rejected"
                elif sts == "审批中":
                    tag = "pending"
                elif sts == "空域无需审批":
                    tag = "no_approval"
                elif sts == "已撤回（未删除）":
                    tag = "withdrawn"
                elif sts == "待提交审批":
                    tag = "draft"
                else:
                    tag = "pending"
                # 日期 -> 奇/偶背景色（按飞行起始日期 planBeg 前 10 位）
                date_key = (row.get("planBeg") or "")[:10]
                if date_key and date_key not in date_index:
                    date_index[date_key] = date_counter
                    date_counter += 1
                date_tag = "date_odd" if (date_index.get(date_key, 0) % 2 == 0) else "date_even"
                # 操作列：根据状态显示可点击文字
                can_cancel = self.apply_service.can_cancel(row)
                can_delete = self.apply_service.can_delete(row)
                cancel_text = "🔁 撤回" if can_cancel else "——"
                delete_text = "🗑 删除" if can_delete else "——"
                action_text = f"{cancel_text}    {delete_text}"
                iid = self.apply_tree.insert("", tk.END, values=(
                    row["planId"], row["applyTime"], row["planType"],
                    row["taskType"], fly_time, sts, _format_area(row),
                    action_text
                ), tags=(date_tag, tag))
                self._apply_row_data[iid] = {
                    "planId": row["planId"],
                    "applySts": sts,
                    "applyStsCode": row.get("applyStsCode", ""),
                    "can_cancel": can_cancel,
                    "can_delete": can_delete,
                }
            self.lbl_list_status.configure(text=f"共 {len(items)} 条记录")
            self._log(f"申请记录已刷新，共 {len(items)} 条")
        except Exception as e:
            self._log(f"刷新申请记录失败: {e}")

    def _on_apply_tree_click(self, event):
        """操作列 cell 内点击：根据点击位置触发撤回/删除。"""
        region = self.apply_tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        col_id = self.apply_tree.identify_column(event.x)
        # 列号是 #1..#N，#8 = "action"
        if col_id != "#8":
            return
        row_id = self.apply_tree.identify_row(event.y)
        if not row_id:
            return
        data = self._apply_row_data.get(row_id)
        if not data:
            return
        # 计算点击在 action 文本内的 x 偏移
        bbox = self.apply_tree.bbox(row_id, "action")
        if not bbox:
            return
        cell_x, _, cell_w, _ = bbox
        rel_x = event.x - cell_x
        # cell 宽 150，居中显示「🔁 撤回    🗑 删除」
        # 简单切分：前一半为撤回，后一半为删除
        if rel_x < cell_w / 2:
            self._on_cancel_clicked(data)
        else:
            self._on_delete_clicked(data)

    def _on_cancel_clicked(self, row_data: dict):
        if not row_data.get("can_cancel"):
            messagebox.showinfo("提示", "只有「审批中」状态的记录才能撤回")
            return
        plan_id = row_data["planId"]
        sts = row_data["applySts"]
        if not messagebox.askyesno("确认撤回", f"将撤回 {plan_id}（{sts}）的申请？\n撤回后此记录会变为「已撤回（未删除）」，如不再需要可继续点击「删除」彻底清除。"):
            return
        self._log(f"正在撤回 {plan_id}…")
        ok, msg = self.apply_service.cancel(plan_id)
        if ok:
            self._log(f"撤回成功: {msg}。如要彻底删除，请点击右侧「🗑 删除」")
            messagebox.showinfo("撤回成功",
                f"{msg}\n\n此记录现在显示为「已撤回（未删除）」。\n如要彻底删除此记录，请继续点击「🗑 删除」按钮。")
        else:
            self._log(f"撤回失败: {msg}")
            messagebox.showerror("撤回失败", msg)
        self._load_apply_list()

    def _on_delete_clicked(self, row_data: dict):
        if not row_data.get("can_delete"):
            messagebox.showinfo("提示", "该记录不可删除")
            return
        plan_id = row_data["planId"]
        if not messagebox.askyesno("确认删除", f"将彻底删除 {plan_id} 的申请？\n此操作不可撤销。"):
            return
        self._log(f"正在删除 {plan_id}…")
        ok, msg = self.apply_service.delete_plan(plan_id)
        if ok:
            self._log(f"删除成功: {msg}")
            messagebox.showinfo("删除成功", msg)
        else:
            self._log(f"删除失败: {msg}")
            messagebox.showerror("删除失败", msg)
        self._load_apply_list()

    def _reload_spaces(self):
        """从 myspace/list 加载用户已订阅空域，更新下拉框。"""
        try:
            if not self._current_user_phone:
                if hasattr(self, "cmb_space"):
                    self.cmb_space["values"] = []
                self._spaces_data = []
                if hasattr(self, "lbl_space_height"):
                    self.lbl_space_height.configure(text="(未登录)", foreground="gray")
                return
            self._log("正在加载空域列表…")
            spaces = self.client.get_space_list() or []
            self._spaces_data = spaces
            if not spaces:
                if hasattr(self, "cmb_space"):
                    self.cmb_space["values"] = []
                if hasattr(self, "lbl_space_height"):
                    self.lbl_space_height.configure(text="(空域为空)", foreground="red")
                self._log("⚠ 该用户没有可用空域，请到 UoM App 上先创建/订阅一个空域", "warn")
                messagebox.showwarning(
                    "无空域",
                    "该账号没有可用空域！\n\n请先用 UoM App 进入【我的→我的空域】→添加一个空域。\n添加完成后回到本程序点【刷新空域】按钮。",
                )
                return
            labels = []
            for s in spaces:
                spc_id = s.get("spcId", "?")
                spc_name = s.get("spcName", "(未命名)")
                spc_top = s.get("spcTop", "?")
                spc_bottom = s.get("spcBottom", "?")
                labels.append(f"[{spc_id}] {spc_name} ({spc_bottom}-{spc_top}m)")
            self.cmb_space["values"] = labels
            # 优先恢复上次选中的空域；找不到才默认第一个
            target_idx = 0
            saved_id = self.settings.get("selected_space_id", "")
            if saved_id:
                for i, s in enumerate(spaces):
                    if s.get("spcId") == saved_id:
                        target_idx = i
                        break
            self.cmb_space.current(target_idx)
            self._on_space_selected()
            self._log(f"已加载 {len(spaces)} 个空域")
        except Exception as e:
            self._log(f"加载空域失败: {e}")
            messagebox.showerror("加载空域失败", str(e))

    def _on_space_selected(self):
        """下拉框选择变更时，更新高度范围显示。"""
        try:
            idx = self.cmb_space.current()
            if 0 <= idx < len(self._spaces_data):
                s = self._spaces_data[idx]
                spc_top = s.get("spcTop", "?")
                spc_bottom = s.get("spcBottom", 0)
                self.lbl_space_height.configure(
                    text=f"高度: {spc_bottom}-{spc_top} 米",
                    foreground="blue",
                )
                # 同步最大飞行高度输入框
                if hasattr(self, "entry_spc_top"):
                    self.entry_spc_top.set(str(spc_top))
                # 持久化选中的空域 spcId
                if s.get("spcId"):
                    self._save_setting("selected_space_id", s.get("spcId"))
        except Exception as e:
            self._log(f"空域选择异常: {e}")

    def _get_selected_space(self):
        """返回当前下拉框选中的空域字典（完整），未选则返回 None。"""
        try:
            idx = self.cmb_space.current()
            if 0 <= idx < len(self._spaces_data):
                return self._spaces_data[idx]
        except Exception:
            pass
        return None

    def _submit_apply(self):
        try:
            phone, user = self._get_current_user()
            if not user:
                messagebox.showwarning("提示", "请先登录或选择用户")
                return
            self._current_user_phone = phone
            self._current_user_name = user.get("nickname", "")
            self._update_status()

            begin_date = self.entry_begin_date.get().strip()
            end_date = self.entry_end_date.get().strip()
            begin_time = f"{int(self.entry_begin_hour.get()):02d}:{int(self.entry_begin_min.get()):02d}"
            end_time = f"{int(self.entry_end_hour.get()):02d}:{int(self.entry_end_min.get()):02d}"
            spc_top = self.entry_spc_top.get().strip()

            if not begin_date or not begin_time or not end_time:
                messagebox.showwarning("提示", "请填写完整的开始和结束时间")
                return

            # 取出选中的空域
            selected_space = self._get_selected_space()
            if not selected_space:
                messagebox.showwarning("提示", "请先在【飞行空域信息】中选择一个空域（点【刷新空域】加载）")
                return

            custom = {"spcTop": int(spc_top) if spc_top.isdigit() else int(selected_space.get("spcTop") or 120)}

            ok, result = self.apply_service.submit(
                user["user_info"], begin_date, begin_time, end_time,
                selected_space=selected_space, custom_params=custom,
            )
            if ok:
                plan_id = result.get("data", "")
                self._log(f"申报成功: planId={plan_id}")
                messagebox.showinfo("申报成功", f"飞行活动申报已提交\n活动编号: {plan_id}")
                self._load_apply_list()
            else:
                self._log(f"申报失败: {result}")
                messagebox.showerror("申报失败", str(result))
        except Exception as e:
            self._log(f"申报异常: {e}")
            messagebox.showerror("申报异常", f"申报过程发生错误:\n{e}")

    def _save_config(self):
        try:
            data = json.loads(self.cfg.config_path.read_text(encoding="utf-8"))
            tmpl = data.get("apply_template", {})
            tmpl["planType"] = self._config_entries["planType"].get().strip()
            tmpl["taskType"] = self._config_entries["taskType"].get().strip()
            tmpl["optType"] = self._config_entries["optType"].get()
            tmpl["flyType"] = self._config_entries["flyType"].get()
            tmpl["spcTop"] = int(self._config_entries["spcTop"].get().strip())
            tmpl["spcBottom"] = int(self._config_entries["spcBottom"].get().strip())
            data["apply_template"] = tmpl
            data["default_date_offset_days"] = int(self._config_entries["提前天数"].get().strip())
            data["default_time_begin"] = self._config_entries["开始时间"].get().strip()
            data["default_time_end"] = self._config_entries["结束时间"].get().strip()
            net = data.get("network", {})
            net["timeout"] = int(self._config_entries["请求超时(秒)"].get().strip())
            net["max_retries"] = int(self._config_entries["最大重试次数"].get().strip())
            net["verify_ssl"] = self._config_entries["SSL验证"].get().strip().lower() == "true"
            data["network"] = net
            with open(self.cfg.config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self._log("配置已保存")
            messagebox.showinfo("提示", "配置已保存")
        except Exception as e:
            messagebox.showerror("错误", f"保存配置失败: {e}")

    def _batch_submit(self):
        phone, user = self._get_current_user()
        if not user:
            messagebox.showwarning("提示", "请先登录或选择用户")
            return
        self._current_user_phone = phone
        self._current_user_name = user.get("nickname", "")
        self._update_status()

        start_date = self.batch_start_date.get().strip()
        end_date = self.batch_end_date.get().strip()
        begin_time = f"{int(self.batch_begin_hour.get()):02d}:{int(self.batch_begin_min.get()):02d}"
        end_time = f"{int(self.batch_end_hour.get()):02d}:{int(self.batch_end_min.get()):02d}"

        if not start_date or not end_date:
            messagebox.showwarning("提示", "请选择起止日期")
            return

        spc_top = 120
        custom = {"spcTop": spc_top}

        # 取出选中的空域（与单次提交保持一致；空域不一致是批量报 500 的关键原因之一）
        selected_space = self._get_selected_space()
        if not selected_space:
            messagebox.showwarning("提示", "请先在【飞行空域信息】中选择一个空域（点【刷新空域】加载）")
            return

        self._log(f"开始批量申报: {start_date} ~ {end_date}, {begin_time}-{end_time}")
        self.lbl_batch_status.configure(text="正在申报中...", foreground="orange")
        self.root.update()

        try:
            results = self.apply_service.batch_submit(
                user["user_info"], start_date, end_date, begin_time, end_time,
                selected_space=selected_space, custom_params=custom,
            )
            ok_count = sum(1 for _, st, _ in results if st == "ok")
            skip_count = sum(1 for _, st, _ in results if st == "skip")
            fail_count = sum(1 for _, st, _ in results if st == "fail")
            for date_str, status, result in results:
                if status == "ok":
                    plan_id = result.get("data", "") if isinstance(result, dict) else ""
                    self._log(f"  {date_str}: 申报成功 (planId={plan_id})")
                elif status == "skip":
                    self._log(f"  {date_str}: 已有申报记录，跳过")
                else:
                    self._log(f"  {date_str}: 申报失败 - {result}")

            status_text = f"完成: {ok_count}成功, {skip_count}跳过, {fail_count}失败"
            self.lbl_batch_status.configure(text=status_text, foreground="green" if fail_count == 0 else "red")
            messagebox.showinfo("批量申报完成", f"成功: {ok_count} 天\n跳过(已有记录): {skip_count} 天\n失败: {fail_count} 天")
            self._load_apply_list()
        except Exception as e:
            self._log(f"批量申报异常: {e}")
            self.lbl_batch_status.configure(text="申报异常", foreground="red")
            messagebox.showerror("批量申报异常", str(e))


def main():
    root = tk.Tk()
    app = UoMGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
