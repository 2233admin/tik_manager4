"""Inspect or rebind a saved work via a private Blender or Houdini process."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from tik_manager4.objects.shot_states import digest
from tik_manager4.objects.shot_profile import check_spec, compare_spec, shot_spec

HOSTS = {".blend": "blender", ".hip": "hython", ".hiplc": "hython"}
USD = {".usd", ".usdc", ".usda"}


def executable(host):
    override = os.environ.get("TIK_" + host.upper() + "_EXE")
    if override:
        path = Path(override)
        if path.is_absolute() and path.is_file():
            return path
        raise FileNotFoundError(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        pattern = (
            "Blender Foundation/Blender */blender.exe"
            if host == "blender"
            else "Side Effects Software/Houdini */bin/hython.exe"
        )
        import re

        options = list(base.glob(pattern))
        if options:
            return max(
                options, key=lambda p: tuple(map(int, re.findall(r"\d+", str(p))))
            )
    found = shutil.which(host)
    if found and Path(found).resolve().parent != Path.cwd().resolve():
        return Path(found)
    raise FileNotFoundError(f"找不到 {host}，可设置 TIK_{host.upper()}_EXE")


def binding_options(scene, source, report):
    suffix = source.suffix.lower()
    options = []
    managed = {
        Path(r["path"]).resolve() for r in report["refs"] if r["kind"] == "collection"
    }
    for ref in sorted(report["refs"], key=lambda r: r["kind"] != "collection"):
        # A USD cache may be only a component of a managed hierarchy. Replacing
        # just its path would leave static objects and ownership on the old USD.
        if ref["kind"] == "cache" and Path(ref["path"]).resolve() in managed:
            continue
        ext = Path(ref["path"]).suffix.lower()
        if ref.get("animated"):
            continue
        if (suffix in USD and ext in USD) or (
            suffix == ext and ext in (".abc", ".blend")
        ):
            options.append(
                (ref["key"], dict(kind=ref["kind"], key=ref["key"], old=ref["path"]))
            )
    if suffix in USD or (scene.suffix.lower() == ".blend" and suffix == ".abc"):
        label = (
            "新建受管集合"
            if scene.suffix.lower() == ".blend"
            else "新建独立 Sublayer 节点"
        )
        options.append((label, dict(kind="new")))
    return options


def _run(command, env, timeout, log):
    with log.open("wb") as output:
        result = subprocess.run(
            command,
            env=env,
            cwd=log.parent,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return result.returncode


def run_worker(request, runner=_run):
    host = HOSTS[Path(request["scene"]).suffix.lower()]
    viewport = host == "blender" and request.get("action") == "Playblast"
    script = Path(__file__).resolve().parents[1] / "dcc" / "scene_worker.py"
    command = [str(executable(host))]
    if host == "blender":
        if viewport:
            # Viewport renders require a graphical context. Prefer a secondary
            # screen during startup, then hide only this capture process.
            x = 48
            qt = sys.modules.get("tik_manager4.ui.Qt")
            app = qt.QtWidgets.QApplication.instance() if qt else None
            if app:
                screens = [s for s in app.screens() if s != app.primaryScreen()]
                if screens:
                    x += screens[0].availableGeometry().x()
            command += ["--window-geometry", str(x), "100", "640", "480"]
        else:
            command.append("-b")
        command += [
            "--factory-startup",
            "--offline-mode",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "-P",
        ]
    command.append(str(script))
    with TemporaryDirectory(prefix="tik-shot-") as tmp:
        job = Path(tmp) / "job.json"
        log = job.with_suffix(".log")
        job.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        env = os.environ.copy()
        for name in (
            "PYTHONHOME",
            "PYTHONPATH",
            "QT_PLUGIN_PATH",
            "QT_QPA_PLATFORM",
            "TIK_DCC",
            "TIK_EXTERNAL_SOURCES",
        ):
            env.pop(name, None)
        for name in ("HOME", "USERPROFILE"):
            if env.get("TIK_ORIGINAL_" + name):
                env[name] = env["TIK_ORIGINAL_" + name]
        env["TIK_SHOT_REQUEST"] = str(job)
        env["TIK_VIEWPORT_JOB"] = "1" if viewport else "0"
        if request.get("media"):
            env.update(TEMP=tmp, TMP=tmp, TMPDIR=tmp)
        # Keep graphics initialization on one thread in our private Windows
        # hython viewport. Concurrent OpenGL/Vulkan startup can crash H22.
        if (
            host == "hython"
            and request.get("action") == "Playblast"
            and os.name == "nt"
        ):
            env["HOUDINI_MAXTHREADS"] = "1"
        code = runner(command, env, None if request.get("media") else 240, log)
        result = job.with_suffix(".result")
        if code or not result.is_file():
            tail = (
                log.read_bytes()[-1400:].decode("utf-8", errors="replace")
                if log.exists()
                else ""
            )
            raise RuntimeError(f"{host} 未完成 ({code})\n{tail}")
        payload = json.loads(result.read_text(encoding="utf-8"))
        if "error" in payload:
            raise RuntimeError(payload["error"])
        return payload["data"]


def received_inputs(manager, task, category):
    """Offer received files and the numbered assembly selected for this shot."""
    root = manager.folder(task, "Inputs")
    for row in manager.rows:
        if (
            row["action"] != "Input"
            or not row.get("enabled")
            or not row.get("output")
            or row["dest"] != category
        ):
            continue
        product = manager.path(row["output"])
        if product.is_file() and root in product.parents:
            yield row, product
    from tik_manager4.objects.shot_assembly import Assembly

    assembly = Assembly(manager, task)
    if assembly.entry.is_file():
        try:
            version = assembly.current()
            path = assembly.directory(version) / assembly.filename
            manifest = assembly.read(version)
            yield (
                dict(
                    action="Assembly",
                    version=version,
                    output=path.relative_to(manager.root).as_posix(),
                    hash=manifest["layers"][assembly.filename],
                ),
                path,
            )
        except (OSError, RuntimeError, ValueError, KeyError):
            # An unavailable optional USD reader must not hide ordinary inputs.
            return


def input_status(manager, task, row, verify=False):
    if row["action"] != "Assembly":
        return manager.status(row)
    from tik_manager4.objects.shot_assembly import Assembly

    assembly = Assembly(manager, task)
    if assembly.current() != row["version"]:
        return "当前组装已切换"
    if verify:
        data = assembly.verify(row["version"])
        if data["spec"] != assembly.spec:
            return "组装与镜头参数不符"
    return "已完成" if manager.path(row["output"]).is_file() else "组装文件缺失"


def build_plan(manager, task, category, label, suffix, inputs, verify=True):
    """Resolve a new, never-existing work plus a fixed set of local handoffs."""
    manager.check()
    if suffix not in (".blend", ".hip", ".hiplc") or category not in task.categories:
        raise ValueError("请选择有效的场景格式和工种")
    spec = shot_spec(task)
    check_spec(spec)
    target = manager.predict(task, category, label, "new" + suffix)
    if not target.stem.endswith("_v001") or target.exists():
        raise ValueError(
            "工作名已占用，请另取工作名。更新已有文件请用「检查场景与引用」。"
        )
    accepted = USD | ({".abc"} if suffix == ".blend" else set())
    choices = {path: row for row, path in received_inputs(manager, task, category)}
    if len(inputs) != len(set(inputs)):
        raise ValueError("重复选择了相同输入")
    for path in inputs:
        if path not in choices or path.suffix.lower() not in accepted:
            raise ValueError(f"输入与镜头、工种或格式不匹配 {path}")
        state = input_status(manager, task, choices[path], verify=verify)
        if state != "已完成":
            raise ValueError(f"{state} · {path.name}")
    return target, spec, {path: choices[path]["hash"] for path in inputs}


def build_scene(manager, task, category, label, suffix, inputs, runner=_run):
    """Reopen a staged file beside its destination before Tik intake."""
    plan = build_plan(manager, task, category, label, suffix, inputs)
    target, spec, hashes = plan

    def verify():
        manager.check()
        if (
            task.is_modified()
            or build_plan(manager, task, category, label, suffix, inputs) != plan
        ):
            raise RuntimeError("镜头或目录已发生变化，请刷新")
        for path, expected in hashes.items():
            if digest(path) != expected:
                raise ValueError(f"输入校验失败 {path.name}")

    verify()
    stage = target.with_name(f"TIKstage_{uuid4().hex}{suffix}")
    stage.parent.mkdir(parents=True, exist_ok=True)
    try:
        request = dict(
            scene=str(stage),
            build=spec,
            shot=task.name,
            inputs=[str(p) for p in inputs],
        )
        report = run_worker(request, runner)
        if not stage.is_file() or any(
            r[3] != "一致" for r in compare_spec(spec, report)
        ):
            raise RuntimeError("重开后帧段、帧率或分辨率未通过检查")
        paths = {Path(ref["path"]).resolve() for ref in report["refs"]}
        if report["missing"] or not set(inputs).issubset(paths):
            raise RuntimeError("新场景引用校验失败")
        verify()
        notes = "Scene Building · " + (", ".join(p.name for p in inputs) or task.name)
        saved = manager.add(task, category, label, stage, notes=notes)
        if saved != target:
            raise RuntimeError(f"实际登记路径有变化，请检查 {saved}")
        return saved, report
    finally:
        stage.unlink(missing_ok=True)


class SceneHandoff:
    def __init__(self, manager, path, runner=_run):
        self.manager = manager
        self.runner = runner
        self.path = manager.path(path)
        if self.path.suffix.lower() not in HOSTS:
            raise ValueError("请选择已入库的 .blend、.hip 或 .hiplc 工程")
        self.work, self.version = manager.project.find_work_by_absolute_path(
            str(self.path)
        )
        if not self.work or not self.path.is_file():
            raise FileNotFoundError(self.path)
        self.task = self.work.parent_task
        self.report = None

    def inspect(self):
        self.signature = digest(self.path)
        self.report = run_worker({"scene": str(self.path)}, self.runner)
        return self.report

    def inputs(self):
        yield from received_inputs(self.manager, self.task, self.work.category)

    def next_path(self):
        name = self.work.construct_names(self.path.suffix)[1]
        return self.manager.path(self.path.parent / name)

    def apply(self, row, binding):
        """Commit the validated stage without overwriting an existing scene."""
        self.manager.check()
        if not self.report:
            raise ValueError("请先检查场景")
        if not any(r == row for r, _ in self.inputs()):
            raise ValueError("输入不匹配当前镜头或工种")
        if input_status(self.manager, self.task, row, verify=True) != "已完成":
            raise ValueError("接收版本有变化，请先更新接收步骤")
        src = self.manager.path(row["output"])
        if digest(src) != row["hash"]:
            raise ValueError("接收文件已被修改，请核对原发布版本")
        if digest(self.path) != self.signature:
            raise RuntimeError("源场景已修改，请重新检查")
        if binding not in [
            data for _, data in binding_options(self.path, src, self.report)
        ]:
            raise ValueError("请选择兼容的场景引用")
        if binding["kind"] != "new" and Path(binding["old"]).resolve() == src:
            raise ValueError("场景已指向这一版，无需保存")
        if binding["kind"] == "new" and any(
            Path(r["path"]).resolve() == src for r in self.report["refs"]
        ):
            raise ValueError("该输入已经在场景中，请选择现有绑定")
        if self.work.get_last_version() != self.version or self.work.is_modified():
            raise RuntimeError("仅允许从最新工作版本更新，请刷新后重试")
        target = self.next_path()
        if target.exists():
            raise FileExistsError(target)
        stage = self.path.with_name(f"TIKstage_{uuid4().hex}{self.path.suffix}")
        try:
            request = dict(
                binding,
                scene=str(self.path),
                output=str(stage),
                input=str(src),
                name=src.stem.rsplit("_v", 1)[0],
            )
            report = run_worker(request, self.runner)
            self.manager.check()
            if (
                target.exists()
                or self.work.is_modified()
                or input_status(self.manager, self.task, row, verify=True) != "已完成"
                or digest(src) != row["hash"]
                or digest(self.path) != self.signature
            ):
                raise RuntimeError("处理期间工作版本或输入有变化，未登记")
            notes = f"Input {row['output']} · {binding.get('key', binding['kind'])}"
            version = self.work.new_version_from_path(str(stage), notes=notes)
            if version == -1 or not target.is_file() or digest(target) != digest(stage):
                raise RuntimeError("Tik 登记校验失败，请检查版本目录")
            return target, report
        finally:
            stage.unlink(missing_ok=True)


def export_product(source, spec, folder, runner=None):
    """Make a product in a private temporary folder before reserving a Tik publish."""
    target = Path(folder) / "product.usdc"
    data = run_worker(
        dict(scene=str(source), export=spec, result_usd=str(target)), runner or _run
    )
    if not target.is_file() or not data.get("prims"):
        raise ValueError("无有效 USD 输出")
    return target, data
