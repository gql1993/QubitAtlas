"""Desktop companion for dwg_station.py. No platform installation or HTTP server required."""
from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from tempfile import TemporaryDirectory
from threading import Thread

if sys.version_info < (3, 11):
    raise SystemExit("请安装 Python 3.11 或更高版本，并保留 Tcl/Tk 组件。")
if __package__:
    from . import dwg_station as station
else:
    try:
        import dwg_station as station
    except ImportError:
        raise SystemExit("启动失败。请将 dwg_station.py 与 dwg_station_ui.py 放在同一个 scripts 目录。")

_INSPECT = "提取图元清单"
_APPLY = "执行已导出的任务并另存回读"
_LIMITS = ("仅处理可信的本地文件。只连接已打开的完整版 AutoCAD，原件保留，不覆盖已有文件。\n"
           "回读只核对模型空间顶层属性。图块内部、OLE、外参及布局须在 CAD 复核，另存可能升级 DWG 版本。")


@dataclass(frozen=True)
class Plan:
    source: Path
    output: Path
    task: Path | None
    raw: bytes | None
    digest: str
    summary: str


def prepare(source, output, task=None):
    """Validate the proposed paths and show the exact task before touching COM."""
    source = station._path(source, ".dwg")
    output = station._path(output, ".dwg" if task else ".json", output=True)
    digest = station._dwg_digest(source)
    lines = [f"原图  {source}", f"SHA-256  {digest}"]
    raw = None
    if task:
        task = station._path(task, ".json")
        receipt = station._path(str(output) + ".review.json", ".json", output=True)
        with task.open("rb") as stream:
            raw = stream.read(16385)
        job = station.read_task(raw)
        if job["source_sha256"] != digest:
            raise ValueError("任务与原图 SHA-256 不匹配，已禁用执行。\n"
                             f"所选原图  {digest}\n任务要求  {job['source_sha256']}")
        args = job["parameters"]
        if job["action"] == "text":
            instruction = f"替换文字为「{args['text']}」"
        elif job["action"] == "radius":
            instruction = f"半径改为 {args['radius']} 图纸单位"
        else:
            instruction = f"WCS 移动  ΔX = {args['dx']}，ΔY = {args['dy']} 图纸单位"
        lines.extend([f"任务  {task}  ·  原图摘要匹配",
                      f"句柄 {job['handle']}  ·  {job['type']}  ·  图层「{job['layer']}」",
                      instruction, f"候选  {output}", f"回执  {receipt}"])
    else:
        lines.append(f"图元清单  {output}")
    return Plan(source, output, task, raw, digest, "\n".join(lines))


def execute(plan):
    """Recheck the selected files and pass only the exact reviewed task bytes to ObjectDBX."""
    if prepare(plan.source, plan.output, plan.task) != plan:
        raise ValueError("文件在核对后发生变化。请重新选择文件并核对。")
    if plan.task:
        with TemporaryDirectory(prefix="qa-job-", dir=plan.output.parent) as scratch:
            job = Path(scratch) / "approved.json"
            job.write_bytes(plan.raw)
            report = station.run(plan.source, plan.output, job)
    else:
        report = station.run(plan.source, plan.output)
    if report["source_sha256"] != plan.digest:
        raise ValueError("实际处理的原图摘要与预览不一致。请勿使用输出文件。")
    if not plan.task:
        return (f"清单已写入  {plan.output}\n"
                f"共 {report['entity_count']} 个顶层图元，其中 {report['editable_count']} 个可编辑。\n"
                "回到 QubitAtlas 的图元编辑，载入此清单，选定图元并导出任务。")
    if report.get("verified") is not True or report.get("task") != station.read_task(plan.raw):
        raise ValueError("回读任务与预览不一致。请勿使用输出文件。")
    return (f"句柄 {report['after']['handle']} 已回读，另 {report['compared_other_entities']} 个图元的核对属性一致。\n"
            f"候选 SHA-256  {report['candidate_sha256']}\n"
            f"在 QubitAtlas 工作站回传入口选择以下三个文件\n{plan.task}\n{plan.output}\n"
            f"{plan.output}.review.json\n回执含原图文字与几何数据，请按原图密级保管。")


def explain(exc):
    if isinstance(exc, FileExistsError):
        return "文件已存在。请另选新的输出文件名，原有文件不会覆盖。"
    if isinstance(exc, OSError):
        return f"文件读写失败。请检查路径、NTFS 硬链接支持及目录权限。\n{exc}"
    if isinstance(exc, (UnicodeError, RecursionError)):
        return "请重新选择 QubitAtlas 导出的 UTF-8 任务文件。"
    if isinstance(exc, (ValueError, RuntimeError)):
        return str(exc)
    return ("ObjectDBX 连接或读写失败。请确认完整版 AutoCAD 已打开、当前未执行命令，"
            "且运行账户、权限级别、DWG 版本和对象支持均匹配。")


def _environment():
    if sys.platform != "win32":
        raise RuntimeError("此工作站工具需要 Windows、Python 3.11+ 和已打开的完整版 AutoCAD。")
    try:
        toolkit = tuple(import_module(name) for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog"))
    except (ImportError, OSError) as exc:
        raise RuntimeError("缺少 tkinter。请修复 Python 3.11+ 安装并勾选 Tcl/Tk 和 IDLE 组件。") from exc
    try:
        import_module("pythoncom")
        import_module("win32com.client")
    except Exception as exc:
        raise RuntimeError(f'未能加载 pywin32。请在此 Python 环境中安装或修复它。\n'
                           f'"{sys.executable}" -m pip install pywin32') from exc
    return toolkit


def _window(root, tk, ttk, dialog):
    root.title("QubitAtlas  ·  AutoCAD 工作站")
    root.minsize(680, 570)
    root.option_add("*Font", ("Microsoft YaHei UI", 10))
    style = ttk.Style(root)
    style.configure("TButton", padding=(12, 7), font=("Microsoft YaHei UI", 10))
    style.configure("TRadiobutton", font=("Microsoft YaHei UI", 11))
    header = tk.Frame(root, bg="#12374a", padx=24, pady=13)
    header.pack(fill="x")
    tk.Label(header, text="QubitAtlas   /   AutoCAD 工作站", bg="#12374a", fg="white",
             font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
    tk.Label(header, text="本机离线交接    ·    需要 Python 3.11+、pywin32 和运行中的完整版 AutoCAD",
             bg="#12374a", fg="#9fddda").pack(anchor="w", pady=(3, 0))
    body = ttk.Frame(root, padding=(24, 14))
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(5, weight=1)
    mode = tk.StringVar(root, value=_INSPECT)
    choices = ttk.Frame(body)
    choices.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 12))
    paths = {name: tk.StringVar(root) for name in ("source", "task", "output")}
    controls, rows = [], {}
    plan, running = None, False
    answers = SimpleQueue()

    def show(title, content, color="#075f59"):
        status.configure(text=title, fg=color)
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("end", content)
        details.configure(state="disabled")
        details.yview_moveto(0)

    def refresh():
        nonlocal plan
        plan = None
        run.configure(state="disabled")
        src, task, out = (paths[k].get() for k in ("source", "task", "output"))
        apply = mode.get() == _APPLY
        if not src or not out or (apply and not task):
            show("等待选择文件", "选择源 DWG 和新建的输出路径。" +
                 ("任务文件应来自 QubitAtlas，系统会在执行前核对原图摘要。" if apply else
                  "清单包含图元文字、句柄、图层与坐标，只应在可信的工程环境中使用。"))
            return
        try:
            plan = prepare(src, out, task if apply else None)
        except Exception as exc:
            show("请重新选择文件", explain(exc), "#9e3b23")
            return
        show("原图摘要匹配，请核对图元和任务" if apply else "原图已检查，请核对清单输出路径", plan.summary)
        run.configure(state="normal")

    def pick(name):
        src = paths["source"].get()
        options = {"parent": root}
        if src:
            options["initialdir"] = str(Path(src).parent)
        if name == "output":
            apply = mode.get() == _APPLY
            ext = ".dwg" if apply else ".json"
            value = dialog.asksaveasfilename(**options, title="选择新文件名，已有文件不允许覆盖",
                      initialfile="candidate.dwg" if apply else "objects.json", confirmoverwrite=False,
                      defaultextension=ext, filetypes=[("DWG" if apply else "JSON", "*" + ext)])
        elif name == "source":
            value = dialog.askopenfilename(**options, title="选择可信的本地 DWG 原件", filetypes=[("DWG", "*.dwg")])
        else:
            value = dialog.askopenfilename(**options, title="选择已导出的单图元任务", filetypes=[("JSON", "*.json")])
        if value:
            paths[name].set(value)
            refresh()

    def switch():
        apply = mode.get() == _APPLY
        for control in rows["task"]:
            control.grid() if apply else control.grid_remove()
        paths["output"].set("")
        rows["output"][0].configure(text="候选 DWG" if apply else "图元清单")
        run.configure(text="执行并另存回读" if apply else _INSPECT)
        refresh()

    def work(current):
        try:
            answers.put((True, execute(current)))
        except Exception as exc:
            answers.put((False, explain(exc)))

    def poll():
        nonlocal running
        try:
            ok, info = answers.get_nowait()
        except Empty:
            root.after(120, poll)
            return
        running = False
        for control in controls:
            control.configure(state="normal")
        show("已完成，请核对输出" if ok else "未通过检查，请重新选择", info,
             "#075f59" if ok else "#9e3b23")

    def start():
        nonlocal running
        if not plan or running:
            return
        running = True
        for control in [*controls, run]:
            control.configure(state="disabled")
        show("正在通过 ObjectDBX 处理，请保持 AutoCAD 打开", plan.summary)
        Thread(target=work, args=(plan,), daemon=False).start()
        root.after(120, poll)

    def close():
        if running:
            status.configure(text="正在核对工作副本，请等待处理完成后再关闭。")
        else:
            root.destroy()

    for choice in (_INSPECT, _APPLY):
        button = ttk.Radiobutton(choices, text=choice, variable=mode, value=choice, command=switch)
        button.pack(side="left", padx=(0, 22))
        controls.append(button)
    for i, (key, label) in enumerate([("source", "原始 DWG"), ("task", "任务 JSON"), ("output", "图元清单")], 1):
        caption = ttk.Label(body, text=label)
        entry = ttk.Entry(body, textvariable=paths[key], state="readonly", width=54)
        choose = ttk.Button(body, text="另存为…" if key == "output" else "选择…", command=lambda k=key: pick(k))
        rows[key] = (caption, entry, choose)
        for col, widget in enumerate(rows[key]):
            widget.grid(row=i, column=col, pady=3, padx=(0, 10 if col != 2 else 0), sticky="ew")
        controls.append(choose)
    status = tk.Label(body, fg="#075f59", font=("Microsoft YaHei UI", 11, "bold"))
    status.grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 6))
    panel = ttk.Frame(body)
    panel.grid(row=5, column=0, columnspan=3, sticky="nsew")
    details = tk.Text(panel, height=10, width=80, padx=12, pady=8, wrap="char", relief="flat",
                      bg="#edf4f5", fg="#16394a", spacing3=3)
    scroll = ttk.Scrollbar(panel, orient="vertical", command=details.yview)
    scroll.pack(side="right", fill="y")
    details.configure(yscrollcommand=scroll.set)
    details.pack(fill="both", expand=True)
    limits = ttk.Label(body, text=_LIMITS, wraplength=650, foreground="#754605")
    limits.grid(row=6, column=0, columnspan=3, sticky="ew", pady=9)
    limits.bind("<Configure>", lambda event: limits.configure(wraplength=event.width))
    run = ttk.Button(body, command=start)
    run.grid(row=7, column=1, columnspan=2, sticky="e")
    root.protocol("WM_DELETE_WINDOW", close)
    switch()


def main():
    try:
        tk, ttk, dialog = _environment()
        root = tk.Tk()
        _window(root, tk, ttk, dialog)
        root.mainloop()
    except RuntimeError as exc:
        print(f"工作站启动失败。{exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"无法打开工作站窗口。请检查 Windows 图形会话及 Python 的 Tcl/Tk 安装。\n{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
