"""Windows double-click entry. CLI invocations bypass Tk entirely."""
from pathlib import Path
import sys


def window():
    import os
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog

    from zhuomo.first_run import install_host, quick_report

    root = tk.Tk()
    root.title("琢磨 Zhuomo  ·  PCB 投板前检查")
    paper, ink, green = "#f1f6f4", "#143c38", "#006d5d"
    root.configure(bg=paper)
    root.resizable(False, False)
    font = "Microsoft YaHei UI"
    root.option_add("*Font", (font, 10))
    buttons = []
    results = queue.Queue()
    busy = False

    def label(parent, text, size=10, color=ink, bold=False, **opts):
        return tk.Label(parent, text=text, font=(font, size, "bold" if bold else "normal"),
                        foreground=color, background=parent["bg"], anchor="w", justify="left", **opts)

    def button(parent, text, command, primary=False):
        control = tk.Button(parent, text=text, command=command, cursor="hand2", relief="flat", borderwidth=0,
                            foreground="white" if primary else green, bg=green if primary else "#e0f0eb",
                            activebackground="#0d574b", activeforeground="white", padx=14, pady=8)
        buttons.append(control)
        return control

    def finish():
        nonlocal busy
        try:
            kind, value = results.get_nowait()
        except queue.Empty:
            root.after(90, finish)
            return
        busy = False
        for control in buttons:
            control.configure(state="normal")
        if kind == "error":
            status.configure(text=value, fg="#98390f")
        elif kind == "install":
            status.configure(text="安装完成。请新开宿主会话，输入「用琢磨检查这块板，只读并生成报告」。", fg=green)
        else:
            status.configure(text=f"报告已保存  {value}", fg=green)
            try:
                os.startfile(str(value))
            except OSError:
                status.configure(text=f"请用浏览器打开  {value}", fg="#98390f")

    def run(project=None, host=None):
        nonlocal busy
        if busy:
            return
        busy = True
        for control in buttons:
            control.configure(state="disabled")
        status.configure(text="正在安装…" if host else "正在读取 PCB 并生成报告…", fg=green)

        def work():
            try:
                if host:
                    results.put(("install", install_host(host)))
                else:
                    results.put(("report", quick_report(project)))
            except (Exception, SystemExit) as exc:
                results.put(("error", str(exc)))

        threading.Thread(target=work, daemon=False).start()
        root.after(90, finish)

    def choose(folder):
        path = filedialog.askdirectory(title="选择含 PCB 的工程目录") if folder else filedialog.askopenfilename(
            title="选择嘉立创 EDA 专业版工程文件", filetypes=[("工程或 PCB", "*.eprj3 *.epcb2 *.epro2")])
        if path:
            run(Path(path))

    banner = tk.Frame(root, bg="#0e3535", padx=26, pady=20)
    banner.pack(fill="x")
    label(banner, "琢磨  Zhuomo    /    PCB 投板前检查", 16, "white", True).pack(anchor="w")
    label(banner, "当前用户使用   ·   内置 Python   ·   无需另配模型 Key", 10, "#a9e4d3").pack(anchor="w", pady=(6, 0))
    body = tk.Frame(root, bg=paper, padx=24, pady=16)
    body.pack(fill="x")

    def card(title, explanation):
        panel = tk.Frame(body, bg="white", padx=20, pady=15)
        panel.pack(fill="x", pady=5)
        label(panel, title, 12, ink, True).pack(anchor="w")
        label(panel, explanation, 10, "#47645e").pack(anchor="w", pady=(5, 12))
        controls = tk.Frame(panel, bg="white")
        controls.pack(anchor="w")
        return controls

    first = card("先看一份检查报告", "本地静态检查，只读工程，不联网查料。样板中可点选 C1 查看绕线。")
    button(first, "打开样板报告", run, True).pack(side="left")
    button(first, "选择工程文件", lambda: choose(False)).pack(side="left", padx=8)
    button(first, "选择目录", lambda: choose(True)).pack(side="left")
    hosts = card("安装到已有的 AI 助手", "使用宿主模型分析电路。仅安装到当前用户，保留已有的不同版本。")
    button(hosts, "安装到 Codex", lambda: run(host="codex"), True).pack(side="left")
    button(hosts, "安装到 Claude Code", lambda: run(host="claude")).pack(side="left", padx=8)
    status = label(body, "报告自动保存在本机，可用浏览器离线查看。", color="#47645e",
                   wraplength=first.winfo_reqwidth()+510)
    status.pack(fill="x", pady=(10, 0))
    root.protocol("WM_DELETE_WINDOW", lambda: None if busy else root.destroy())
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        window()
    else:
        from zhuomo.cli import main

        sys.exit(main())
