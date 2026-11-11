"""本机分盘迁移：在线预复制与需要 sudo 的停写切换分开执行。"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import secrets
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

PROJECT = Path("/home/jing/Developer/minimax")
DATA = Path("/mnt/1C46F5D146F5ABA0")
SSD = Path("/srv/ai-storage")
NPM_CACHE = Path("/home/jing/.npm/_cacache")
DOCKER_OLD_ROOT = Path("/var/lib/docker")
DOCKER_CONFIG = Path("/etc/docker/daemon.json")
DEVICE = Path("/dev/disk/by-id/nvme-J.ZAO_QL_SERIES_1TB_SSD_MJH305T000789")
SERVICES = ("minimax-mobile.service", "minimax-lip-sync.service", "minimax-comfyui.service")
TARGET_INVENTORY = Path(__file__).resolve().parents[2] / "configs/storage-target-inventory.json"


def inventory(root):
    rows = []

    def fail(error):
        raise error

    for base, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in dirs + files:
            path = Path(base) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (
                stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
            ):
                raise RuntimeError(f"目标盘存在未知类型或链接：{path}")
            row = {
                "path": str(path.relative_to(root)),
                "type": "directory" if path.is_dir() else "file",
                "size": info.st_size if path.is_file() else 0,
            }
            if path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    while chunk := stream.read(8 * 1024 * 1024):
                        digest.update(chunk)
                row["sha256"] = digest.hexdigest()
            rows.append(row)
    return sorted(rows, key=lambda row: row["path"])


@dataclass(frozen=True)
class Mount:
    path: Path
    uuid: str
    fstype: str


DATA_MOUNT = Mount(DATA, "1C46F5D146F5ABA0", "fuseblk")


def replace_block(text, key, body):
    begin, end = f"# BEGIN minimax-storage {key}\n", f"# END minimax-storage {key}\n"
    if text.count(begin) != text.count(end) or text.count(begin) > 1:
        raise RuntimeError("迁移配置块不完整，拒绝覆盖")
    block = begin + body.rstrip() + "\n" + end
    if begin in text:
        start = text.index(begin)
        finish = text.index(end, start) + len(end)
        return text[:start] + block + text[finish:]
    return text.rstrip() + "\n" + block


def atomic_write(path, content, mode=0o600, *, owner=None, parent_owner=None):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise RuntimeError("配置必须是无上级跳转的绝对路径")
    directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    temporary = f".{path.name}.{secrets.token_hex(8)}.tmp"
    try:
        for component in path.parent.parts[1:]:
            created = False
            with contextlib.suppress(FileExistsError):
                os.mkdir(component, 0o755, dir_fd=directory)
                created = True
            try:
                child = os.open(
                    component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
                )
            except OSError as error:
                raise RuntimeError(f"配置父目录不可用（禁止链接）：{path}") from error
            os.close(directory)
            directory = child
            if created and owner:
                os.fchown(directory, *owner)
        try:
            existing = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            existing = None
        if existing and not stat.S_ISREG(existing.st_mode):
            raise RuntimeError(f"配置路径不是普通文件或存在链接：{path}")
        fd = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=directory
        )
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            if owner:
                os.fchown(stream.fileno(), *owner)
            os.fsync(stream.fileno())
        if parent_owner:
            os.fchown(directory, *parent_owner)
        os.replace(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=directory)
        os.close(directory)


class Migration:
    def __init__(self, state, *, run=subprocess.run, fstab=Path("/etc/fstab")):
        self.state = Path(state)
        self.state_file = self.state / "state.json"
        self.run = run
        self.fstab = fstab

    def command(self, args, **kwargs):
        try:
            return self.run(
                [str(arg) for arg in args],
                check=True,
                text=True,
                capture_output=True,
                env={**os.environ, "LC_ALL": "C", "LANGUAGE": ""},
                **kwargs,
            ).stdout
        except subprocess.CalledProcessError as error:
            # 只展示设备/挂载诊断；不把数据库备份或其他可能敏感的 stdout 打进终端。
            if Path(args[0]).name in {
                "smartctl",
                "lsblk",
                "findmnt",
                "sfdisk",
                "mount",
                "umount",
                "mkfs.ext4",
                "blkid",
            }:
                detail = "\n".join(part for part in (error.stdout, error.stderr) if part)
                if detail:
                    error.add_note(f"原生命令诊断输出：\n{detail[:8000]}")
            raise

    @staticmethod
    def root():
        if os.geteuid() != 0:
            raise RuntimeError("此阶段需要 sudo；请在本机终端输入密码")

    def load(self):
        return json.loads(self.state_file.read_text()) if self.state_file.exists() else {}

    def save(self, data):
        atomic_write(self.state_file, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def verify_fstab_entry(self, entry):
        # 原 fstab 含已缺失磁盘的 nofail 项，不替用户修改，也不让无关旧项阻断本轮校验。
        candidate = self.state / "fstab-entry.check"
        atomic_write(candidate, entry)
        self.command(["findmnt", "--verify", "--tab-file", candidate])

    def guard_sources(self, pairs=None):
        records = self.load().get("binds", {})
        if pairs is None:
            pairs = [
                (Path(source), Path(record["destination"])) for source, record in records.items()
            ]
        for source, destination in pairs:
            record = records.get(str(source))
            if record and (
                record["destination"] != str(destination)
                or not source.exists()
                or not destination.exists()
                or not source.samefile(destination)
            ):
                raise RuntimeError(
                    f"已有迁移路径未正确挂载，禁止把空占位目录同步到唯一副本：{source}"
                )

    @staticmethod
    def assert_queue_empty():
        with urlopen("http://127.0.0.1:8188/queue", timeout=5) as response:
            queue = json.load(response)
        if not isinstance(queue, dict) or any(
            not isinstance(queue.get(key), list) for key in ("queue_running", "queue_pending")
        ):
            raise RuntimeError("ComfyUI 队列响应不完整，拒绝假定空闲")
        if queue["queue_running"] or queue["queue_pending"]:
            raise RuntimeError("ComfyUI 队列非空，拒绝停服")

    def mounted(self, mount):
        result = json.loads(
            self.command(
                ["findmnt", "--json", "--output", "TARGET,UUID,FSTYPE", "--target", mount.path]
            )
        )["filesystems"]
        if len(result) != 1:
            raise RuntimeError("无法唯一确定挂载")
        row = result[0]
        if (
            row.get("target") != str(mount.path)
            or row.get("uuid") != mount.uuid
            or row.get("fstype") != mount.fstype
        ):
            raise RuntimeError(f"磁盘未正确挂载，拒绝写入：{mount.path}")

    @staticmethod
    def safe_destination(destination, mount):
        destination = Path(destination)
        if not destination.is_relative_to(mount.path) or destination == mount.path:
            raise RuntimeError("目标必须在数据盘子目录内")
        cursor = destination
        while True:
            if cursor.is_symlink():
                raise RuntimeError(f"目标路径含链接：{cursor}")
            if cursor == mount.path:
                break
            cursor = cursor.parent

    @staticmethod
    def rsync_options(mount):
        if mount.fstype == "ext4":
            return ["-aHAX", "--numeric-ids"]
        return ["-rltH", "--no-perms", "--no-owner", "--no-group", "--omit-dir-times"]

    def stage(self, pairs, mount, *, final=False):
        if final:
            self.root()
        self.mounted(mount)
        self.guard_sources(pairs)
        for source, destination in pairs:
            self.safe_destination(destination, mount)
            if source.is_symlink() or not source.is_dir():
                raise RuntimeError(f"源目录缺失或是链接：{source}")
            if destination.exists() and source.samefile(destination):
                continue
            destination.mkdir(parents=True, exist_ok=True)
            print(f"复制：{source} → {destination}", flush=True)
            self.command(
                [
                    "rsync",
                    *self.rsync_options(mount),
                    *(["--delete"] if final else []),
                    f"{source}/",
                    f"{destination}/",
                ]
            )

    def verify_pair(self, source, destination, mount):
        self.mounted(mount)
        self.safe_destination(destination, mount)
        output = self.command(
            [
                "rsync",
                *self.rsync_options(mount),
                "--checksum",
                "--dry-run",
                "--delete",
                "--itemize-changes",
                "--out-format=%i %n%L",
                f"{source}/",
                f"{destination}/",
            ]
        )
        if output.strip():
            raise RuntimeError(f"内容校验不一致，源目录保留：{source}\n{output[:2000]}")

    @staticmethod
    def bind_entry(source, destination, mount):
        def escape(value):
            return str(value).replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011")

        return (
            f"{escape(destination)} {escape(source)} none "
            f"bind,nofail,x-systemd.requires-mounts-for={escape(mount.path)} 0 0\n"
        )

    def switch(self, source, destination, mount):
        self.root()
        self.mounted(mount)
        self.safe_destination(destination, mount)
        state = self.load()
        records = state.setdefault("binds", {})
        record = records.get(str(source))
        if record:
            if record["destination"] != str(destination) or record["uuid"] != mount.uuid:
                raise RuntimeError("已有迁移记录与目标不符")
            if source.exists() and source.samefile(destination):
                if record["phase"] == "switching":
                    record["phase"] = "mounted"
                    self.save(state)
                return
            raise RuntimeError(f"存在未完成的切换，请先核查：{source}")
        backup = source.with_name(source.name + ".storage-backup")
        if backup.exists() or backup.is_symlink():
            raise RuntimeError(f"备份已存在，拒绝覆盖：{backup}")
        self.verify_pair(source, destination, mount)
        original_fstab = self.fstab.read_text()
        if not (self.state / "fstab.original").exists():
            atomic_write(self.state / "fstab.original", original_fstab)
        records[str(source)] = {
            "destination": str(destination),
            "backup": str(backup),
            "uuid": mount.uuid,
            "disk": str(mount.path),
            "fstype": mount.fstype,
            "phase": "switching",
        }
        self.save(state)
        key = str(source).replace(" ", "_")
        fstab_changed = False
        try:
            source.rename(backup)
            source.mkdir(mode=0o555)
            entry = self.bind_entry(source, destination, mount)
            self.verify_fstab_entry(entry)
            updated = replace_block(original_fstab, key, entry)
            fstab_changed = True
            atomic_write(self.fstab, updated, 0o644)
            self.command(["systemctl", "daemon-reload"])
            self.command(["mount", "--bind", destination, source])
            if not source.samefile(destination):
                raise RuntimeError("bind mount 未生效")
        except BaseException:
            # 若挂载已生效，保留现场，绝不删除仍挂载的数据或伪装成自动恢复。
            if not source.exists() or not source.samefile(destination):
                if backup.exists():
                    if source.exists():
                        source.rmdir()
                    backup.rename(source)
                if fstab_changed:
                    atomic_write(self.fstab, original_fstab, 0o644)
                records.pop(str(source))
                self.save(state)
            raise
        records[str(source)]["phase"] = "mounted"
        self.save(state)

    def cleanup(self, *, exclude_sources=(), use_existing_verification=False):
        self.root()
        state = self.load()
        records = state.get("binds", {})
        excluded = set(map(str, exclude_sources))
        unknown = excluded.difference(records)
        if unknown:
            raise RuntimeError("排除项未登记，拒绝清理：" + ", ".join(sorted(unknown)))
        for name, record in records.items():
            if name in excluded:
                print(f"按指定范围保留旧副本：{record['backup']}", flush=True)
                continue
            source, destination, backup = (
                Path(name),
                Path(record["destination"]),
                Path(record["backup"]),
            )
            mount = Mount(Path(record["disk"]), record["uuid"], record["fstype"])
            self.mounted(mount)
            self.safe_destination(destination, mount)
            if record["phase"] not in ("mounted", "cleaning", "cleaned") or not source.samefile(
                destination
            ):
                raise RuntimeError(f"未完成挂载，不能清理：{source}")
            if record["phase"] == "cleaned":
                continue
            if backup.is_symlink() or backup != source.with_name(source.name + ".storage-backup"):
                raise RuntimeError("备份路径异常")
            if record["phase"] == "mounted":
                if source == NPM_CACHE:
                    print(f"按用户授权丢弃可重建的 npm 旧缓存：{backup}", flush=True)
                    record["cleanup_disposable_cache"] = True
                elif use_existing_verification:
                    # mounted 只在 switch 已完成 checksum 并验证 bind 生效后登记。
                    print(f"复用切换时已完成的内容校验：{backup}", flush=True)
                    record["cleanup_verification"] = "at-switch"
                else:
                    print(f"完整校验旧副本：{backup}", flush=True)
                    self.verify_pair(backup, destination, mount)
                    record["cleanup_verified"] = True
                record["phase"] = "cleaning"
                self.save(state)
            if not (
                record.get("cleanup_verified")
                or (source == NPM_CACHE and record.get("cleanup_disposable_cache"))
                or record.get("cleanup_verification") == "at-switch"
            ):
                raise RuntimeError("缺少清理前校验记录")
            if backup.exists():
                shutil.rmtree(backup)
            record["phase"] = "cleaned"
            self.save(state)
            print(f"已清理旧副本：{backup}", flush=True)

    def cleanup_docker(self):
        self.root()
        state = self.load()
        snapshot = state.get("docker", {})
        if snapshot.get("phase") != "verified" or not state.get("ssd_uuid"):
            raise RuntimeError("Docker 迁移尚未验收，不能删除旧目录")
        mount = Mount(SSD, state["ssd_uuid"], "ext4")
        self.mounted(mount)
        destination = SSD / "docker"
        self.safe_destination(destination, mount)
        active = self.command(
            ["systemctl", "show", "docker.service", "--property=ActiveState", "--value"],
            timeout=10,
        ).strip()
        if active != "active":
            raise RuntimeError("Docker daemon 未运行，不能删除旧目录")
        info = json.loads(
            self.command(
                ["docker", "--host=unix:///var/run/docker.sock", "info", "--format", "{{json .}}"],
                timeout=10,
            )
        )
        config = json.loads(DOCKER_CONFIG.read_text())
        if (
            info.get("ServerErrors")
            or info.get("DockerRootDir") != str(destination)
            or info.get("Driver") != "overlay2"
            or config.get("data-root") != str(destination)
        ):
            raise RuntimeError("Docker 当前存储或持久配置未指向新盘，拒绝清理")
        old = DOCKER_OLD_ROOT
        if old.is_symlink() or (old.exists() and not old.is_dir()):
            raise RuntimeError("Docker 旧目录类型异常")
        mounts = json.loads(
            self.command(["findmnt", "--json", "--list", "--output", "TARGET"], timeout=10)
        )["filesystems"]
        if any(Path(row["target"]).is_relative_to(old) for row in mounts):
            raise RuntimeError("Docker 旧目录内仍有挂载，拒绝删除")
        if old.exists() and old.samefile(destination):
            raise RuntimeError("Docker 旧目录与新目录是同一对象，拒绝删除")
        if snapshot.get("old_root_cleanup") == "cleaned":
            if old.exists():
                raise RuntimeError("Docker 已清理的旧目录重新出现，请先核查")
            print("Docker 旧目录此前已清理。", flush=True)
            return
        snapshot["old_root_cleanup"] = "cleaning"
        self.save(state)
        if old.exists():
            print(f"清理已停用的 Docker 旧目录：{old}", flush=True)
            shutil.rmtree(old)
        snapshot["old_root_cleanup"] = "cleaned"
        self.save(state)
        print("Docker 旧目录已清理；新盘上的镜像、容器和数据卷保持不变。", flush=True)

    @staticmethod
    def validate_device(row):
        if (
            row.get("serial") != "MJH305T000789"
            or not 950_000_000_000 < int(row["size"]) < 1_100_000_000_000
        ):
            raise RuntimeError("目标盘序列号或容量不符，拒绝格式化")

    def prepare_ssd(self):
        self.root()
        device = json.loads(
            self.command(
                [
                    "lsblk",
                    "-J",
                    "--tree",
                    "-b",
                    "-o",
                    "PATH,SERIAL,SIZE,TYPE,FSTYPE,UUID,LABEL,MOUNTPOINTS",
                    DEVICE,
                ]
            )
        )["blockdevices"][0]
        self.validate_device(device)
        children = device.get("children", [])
        if len(children) != 1 or children[0]["type"] != "part":
            raise RuntimeError("目标盘不再是已确认的单分区布局")
        partition = Path(str(DEVICE) + "-part1")
        if partition.resolve() != Path(children[0]["path"]):
            raise RuntimeError("分区稳定标识不匹配")
        part = children[0]
        state = self.load()
        if part["fstype"] == "ext4":
            if part.get("uuid") != state.get("ssd_uuid"):
                raise RuntimeError("发现未经本工具确认的 ext4 分区，拒绝重格式化")
        else:
            if part["fstype"] != "ntfs" or part["uuid"] != "E6205E35205E0D45":
                raise RuntimeError("目标盘原文件系统身份不符")
            mounts = [p for p in part.get("mountpoints", []) if p]
            if mounts != ["/media/jing/E6205E35205E0D45"]:
                raise RuntimeError("目标盘挂载状态变化，需重新核验")
            old_mount = Path(mounts[0])
            expected_inventory = json.loads(TARGET_INVENTORY.read_text())
            if not expected_inventory or inventory(old_mount) != expected_inventory:
                raise RuntimeError("目标盘内容与完整清单不符，停止格式化")
            atomic_write(
                self.state / "ssd-inventory.json", json.dumps(expected_inventory, indent=2)
            )
            # -a 还会查询该 NVMe 拒绝的自检日志；只请求身份、健康状态及必要属性。
            health = json.loads(self.command(["smartctl", "-H", "-A", "-i", "-j", DEVICE]))
            nvme = health.get("nvme_smart_health_information_log", {})
            if (
                health.get("smart_status", {}).get("passed") is not True
                or nvme.get("critical_warning") != 0
                or nvme.get("media_errors") != 0
                or health.get("smartctl", {}).get("exit_status") != 0
            ):
                raise RuntimeError("SMART 不完整或存在健康异常，停止格式化")
            if health.get("serial_number") != "MJH305T000789":
                raise RuntimeError("SMART 返回的设备身份与目标盘不符，停止格式化")
            atomic_write(self.state / "ssd-smart.json", json.dumps(health, indent=2))
            atomic_write(
                self.state / "ssd-partitions.txt", self.command(["sfdisk", "--dump", DEVICE])
            )
            self.command(["umount", old_mount])
            self.command(["mkfs.ext4", "-F", "-m", "1", "-L", "ai-storage", partition])
            state["ssd_uuid"] = self.command(
                ["blkid", "-s", "UUID", "-o", "value", partition]
            ).strip()
            self.save(state)
        if SSD.is_symlink():
            raise RuntimeError("SSD 挂载路径存在链接")
        SSD.mkdir(mode=0o755, parents=True, exist_ok=True)
        original = self.fstab.read_text()
        if not (self.state / "fstab.original").exists():
            atomic_write(self.state / "fstab.original", original)
        entry = f"UUID={state['ssd_uuid']} {SSD} ext4 defaults,nofail,x-systemd.device-timeout=15s 0 2\n"
        self.verify_fstab_entry(entry)
        atomic_write(self.fstab, replace_block(original, "ssd", entry), 0o644)
        self.command(["systemctl", "daemon-reload"])
        if not os.path.ismount(SSD):
            self.command(["mount", SSD])
        mount = Mount(SSD, state["ssd_uuid"], "ext4")
        self.mounted(mount)
        return mount

    @staticmethod
    def runtime_roots():
        roots = [
            PROJECT / "third_party" / app / ".venv"
            for app in ("ComfyUI", "audio-breeze", "MeanVC2", "SoulX-FlashHead")
        ] + [
            Path("/home/jing/.cache/uv"),
            PROJECT / ".cache/uv",
            Path("/tmp/uv-meanvc-cache"),
            Path("/tmp/flow-uv-cache"),
            PROJECT / "third_party/SoulX-FlashHead/.compile-cache",
        ]
        return [p for p in roots if p.is_dir()]

    def runtime(self, mount, *, stage_only=False):
        self.root()
        self.mounted(mount)
        self.guard_sources()
        roots = self.runtime_roots()
        if not roots:
            raise RuntimeError("没有找到运行环境和缓存，拒绝报告迁移成功")
        target = SSD / "runtime"
        self.safe_destination(target, mount)
        target.mkdir(parents=True, exist_ok=True)
        pairs = [(p, target / p.relative_to("/")) for p in roots]
        pending = [p for p, dest in pairs if not (dest.exists() and p.samefile(dest))]
        # 单次 rsync -H 才能跨这批源目录识别共享 inode。
        if pending:
            self.command(
                [
                    "rsync",
                    "-aHAXR",
                    "--numeric-ids",
                    *([] if stage_only else ["--delete"]),
                    *[f"{p}/" for p in pending],
                    f"{target}/",
                ]
            )
        if stage_only:
            return
        for source, destination in pairs:
            self.switch(source, destination, mount)
        self.install_user_guards()

    def user_systemctl(self, *args):
        account = pwd.getpwnam("jing")
        return self.command(
            [
                "runuser",
                "-u",
                "jing",
                "--",
                "env",
                f"XDG_RUNTIME_DIR=/run/user/{account.pw_uid}",
                f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{account.pw_uid}/bus",
                "systemctl",
                "--user",
                *args,
            ]
        )

    @contextlib.contextmanager
    def stopped_apps(self):
        self.root()
        if self.load().get("apps_phase") in ("stopping", "stopped", "restoring"):
            raise RuntimeError("应用服务存在未完成停服记录，先执行 restore-apps，不能覆盖恢复快照")
        running = []
        for service in SERVICES:
            if (
                self.user_systemctl("show", service, "--property=ActiveState", "--value").strip()
                != "active"
            ):
                continue
            fragment = self.user_systemctl(
                "show", service, "--property=FragmentPath", "--value"
            ).strip()
            if not fragment:
                raise RuntimeError(f"无法保存服务启动定义：{service}")
            content = Path(fragment).read_text()
            atomic_write(self.state / "services" / service, content)
            running.append((service, content))
        state = self.load()
        state["active_apps"] = [s for s, _ in running]
        state["apps_phase"] = "stopping"
        self.save(state)
        # transient 单元 CollectMode 会在 stop 后消失，先保存恢复定义，不能直接假设 restart 可用。
        try:
            for service, _ in running:
                if service == "minimax-comfyui.service":
                    # 先关闭网站和独立入口，再在实际停止 ComfyUI 的边界重新核对。
                    self.assert_queue_empty()
                self.user_systemctl("stop", service)
            state = self.load()
            state["apps_phase"] = "stopped"
            self.save(state)
            yield
        finally:
            self.restore_apps()

    @staticmethod
    def user_runtime():
        return Path(f"/run/user/{pwd.getpwnam('jing').pw_uid}")

    def restore_apps(self):
        self.root()
        state = self.load()
        if "active_apps" not in state:
            raise RuntimeError("尚未记录应用服务快照")
        state["apps_phase"] = "restoring"
        self.save(state)
        account = pwd.getpwnam("jing")
        for service in reversed(state["active_apps"]):
            if service not in SERVICES:
                raise RuntimeError("服务恢复清单包含未知单元")
            content = (self.state / "services" / service).read_text()
            fragment = self.user_systemctl(
                "show", service, "--property=FragmentPath", "--value"
            ).strip()
            if not fragment:
                runtime = self.user_runtime() / "systemd/user" / service
                atomic_write(
                    runtime,
                    content,
                    0o600,
                    owner=(account.pw_uid, account.pw_gid),
                    parent_owner=(account.pw_uid, account.pw_gid),
                )
        self.user_systemctl("daemon-reload")
        for service in reversed(state["active_apps"]):
            self.user_systemctl("start", service)
        state["apps_phase"] = "restored"
        self.save(state)

    def install_user_guards(self):
        state = self.load()
        paths = [Path(p) for p in state.get("binds", {}) if not p.startswith("/tmp/")]
        body = "[Service]\n" + "".join(
            f"ExecStartPre=/usr/bin/mountpoint --quiet {p}\n" for p in paths
        )
        account = pwd.getpwnam("jing")
        for service in SERVICES:
            path = Path(account.pw_dir) / ".config/systemd/user" / (service + ".d") / "storage.conf"
            if path.exists() and path.read_text() != body:
                atomic_write(self.state / "guards" / service, path.read_text())
            atomic_write(
                path,
                body,
                0o644,
                owner=(account.pw_uid, account.pw_gid),
                parent_owner=(account.pw_uid, account.pw_gid),
            )

    def docker(self, mount):
        self.root()
        self.mounted(mount)
        destination = SSD / "docker"
        self.safe_destination(destination, mount)
        state = self.load()
        info = json.loads(self.command(["docker", "info", "--format", "{{json .}}"]))
        if info.get("ServerErrors"):
            raise RuntimeError("Docker daemon 查询失败")
        if info.get("DockerRootDir") == str(destination):
            if not state.get("docker"):
                raise RuntimeError("Docker 已指向新盘但缺少原始快照")
            if state["docker"].get("phase") == "verified":
                return
            self.finish_docker()
            return
        if info.get("Driver") != "overlay2" or info.get("DockerRootDir") != "/var/lib/docker":
            raise RuntimeError("Docker 存储方案与计划不符，停止")
        if state.get("docker"):
            raise RuntimeError("Docker 存在未完成迁移，先按原始快照恢复服务；拒绝覆盖快照")
        config_path = DOCKER_CONFIG
        original = config_path.read_text() if config_path.exists() else "{}\n"
        config = json.loads(original)
        if config.get("data-root", "/var/lib/docker") != "/var/lib/docker":
            raise RuntimeError("Docker 配置存在其他 data-root")
        running = self.command(["docker", "ps", "-q", "--no-trunc"]).split()
        images = sorted(self.command(["docker", "image", "ls", "-q", "--no-trunc"]).split())
        volumes = sorted(self.command(["docker", "volume", "ls", "-q"]).split())
        atomic_write(self.state / "daemon.json.original", original)
        databases = self.command(
            ["docker", "ps", "--filter", "name=supabase_db_", "--format", "{{.Names}}"]
        ).split()
        for name in databases:
            dump = self.command(["docker", "exec", name, "pg_dumpall", "--username", "postgres"])
            if not dump.strip() or "PostgreSQL database cluster dump complete" not in dump:
                raise RuntimeError("数据库备份未完整完成")
            atomic_write(self.state / f"{name}.sql", dump)
        state["docker"] = {
            "running": running,
            "images": images,
            "volumes": volumes,
            "databases": databases,
            "phase": "stopping",
        }
        self.save(state)
        if running:
            self.command(["docker", "stop", "--time", "60", *running])
        self.command(["systemctl", "stop", "docker.service", "docker.socket"])
        try:
            self.stage([(Path("/var/lib/docker"), destination)], mount, final=True)
            self.verify_pair(Path("/var/lib/docker"), destination, mount)
            config["data-root"] = str(destination)
            candidate = self.state / "daemon.json.new"
            atomic_write(candidate, json.dumps(config, indent=2) + "\n")
            self.command(["dockerd", "--validate", "--config-file", candidate])
            atomic_write(config_path, candidate.read_text())
            dropin = Path("/etc/systemd/system/docker.service.d/minimax-storage.conf")
            if dropin.exists() and dropin.read_text() != f"[Unit]\nRequiresMountsFor={SSD}\n":
                raise RuntimeError("Docker 挂载保护配置已存在且内容不同")
            atomic_write(dropin, f"[Unit]\nRequiresMountsFor={SSD}\n", 0o644)
            self.command(["systemctl", "daemon-reload"])
            self.command(["systemctl", "start", "docker.service"])
            new_info = json.loads(self.command(["docker", "info", "--format", "{{json .}}"]))
            if new_info.get("DockerRootDir") != str(destination):
                raise RuntimeError("Docker 未从新盘启动")
            state = self.load()
            state["docker"]["phase"] = "switched"
            self.save(state)
            self.finish_docker()
        except BaseException:
            if self.load().get("docker", {}).get("phase") == "switched":
                print(
                    "Docker 已切到新盘，健康验收尚未完成；旧目录仅作备份。待服务就绪后执行 finalize-docker，不要重跑复制或直接切回旧盘。",
                    flush=True,
                )
            else:
                print(
                    "Docker 迁移未完成；旧 /var/lib/docker 与数据库备份均保留，请按状态文件恢复。",
                    flush=True,
                )
            raise

    def finalize_docker(self):
        self.root()
        state = self.load()
        if not state.get("ssd_uuid") or not state.get("docker"):
            raise RuntimeError("缺少原始迁移快照，不能补验收")
        self.mounted(Mount(SSD, state["ssd_uuid"], "ext4"))
        self.guard_sources()
        active = self.command(
            ["systemctl", "show", "docker.service", "--property=ActiveState", "--value"], timeout=10
        ).strip()
        if active != "active":
            raise RuntimeError("Docker 守护进程未运行，拒绝连接 socket 触发启动；请先检查服务状态")
        info = json.loads(self.command(["docker", "info", "--format", "{{json .}}"], timeout=10))
        if info.get("DockerRootDir") != str(SSD / "docker") or info.get("Driver") != "overlay2":
            raise RuntimeError("Docker 未从已确认的新盘目录运行，不能标记完成")
        self.finish_docker(start=False)

    def finish_docker(self, *, attempts=None, pause=None, start=True, timeout=600, clock=None):
        if timeout <= 0 or (attempts is not None and attempts < 1):
            raise ValueError("健康检查期限和重试次数必须为正数")
        pause = time.sleep if pause is None else pause
        clock = time.monotonic if clock is None else clock
        deadline = clock() + timeout
        state = self.load()
        snapshot = state["docker"]
        pending = []

        def expired():
            return RuntimeError(
                "Docker 健康验收超时；仍未就绪：" + ("; ".join(pending) or "健康查询未完成")
            )

        def execute(args, *, limit=10):
            remaining = deadline - clock()
            if remaining <= 0:
                raise expired()
            return self.command(args, timeout=min(limit, remaining))

        if (
            sorted(execute(["docker", "image", "ls", "-q", "--no-trunc"]).split())
            != snapshot["images"]
        ):
            raise RuntimeError("Docker 镜像清单不一致")
        if sorted(execute(["docker", "volume", "ls", "-q"]).split()) != snapshot["volumes"]:
            raise RuntimeError("Docker 卷清单不一致")
        if start and snapshot["running"]:
            execute(["docker", "start", *snapshot["running"]], limit=120)
        attempt = 0
        previous = None
        while True:
            if clock() >= deadline:
                raise expired()
            attempt += 1
            pending = []
            for name in snapshot.get("databases", []):
                try:
                    execute(
                        [
                            "docker",
                            "exec",
                            name,
                            "pg_isready",
                            "--username",
                            "postgres",
                            "--timeout=2",
                        ]
                    )
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pending.append(f"数据库 {name} 未就绪")
            for container in snapshot["running"]:
                try:
                    payload = json.loads(
                        execute(
                            [
                                "docker",
                                "inspect",
                                "--format",
                                '{"name":{{json .Name}},"state":{{json .State}}}',
                                container,
                            ]
                        )
                    )
                    row = payload["state"]
                    name = payload["name"].lstrip("/")
                    health = row.get("Health", {}).get("Status", "none")
                    if (
                        not row.get("Running")
                        or row.get("Paused")
                        or row.get("Restarting")
                        or health not in ("healthy", "none")
                    ):
                        pending.append(
                            f"{name}: state={row.get('Status', 'unknown')}, health={health}"
                        )
                except (
                    subprocess.CalledProcessError,
                    subprocess.TimeoutExpired,
                    ValueError,
                    KeyError,
                    TypeError,
                ):
                    pending.append(f"容器 {container[:12]} 状态查询失败")
            if not pending:
                snapshot["phase"] = "verified"
                self.save(state)
                print("Docker 原镜像、数据卷和迁移前运行容器已通过健康验收。", flush=True)
                return
            if clock() >= deadline or (attempts is not None and attempt >= attempts):
                raise expired()
            current = "; ".join(pending)
            if current != previous:
                print("等待服务就绪：" + current, flush=True)
                previous = current
            pause(min(2, max(0, deadline - clock())))


def model_pairs():
    return [
        (PROJECT / "models", DATA / "minimax-storage/models"),
        (PROJECT / "third_party/ComfyUI/models", DATA / "minimax-storage/comfyui-models"),
    ]


def cache_pairs():
    sources = [
        (Path("/home/jing/.cache/pip"), "pip"),
        (NPM_CACHE, "npm"),
        (Path("/home/jing/.cache/modelscope"), "legacy-modelscope"),
    ]
    return [
        (source, DATA / "minimax-storage/cache" / name)
        for source, name in sources
        if source.is_dir()
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "check",
            "stage-models",
            "stage-caches",
            "apply",
            "verify",
            "cleanup",
            "restore-apps",
            "finalize-docker",
        ),
    )
    parser.add_argument(
        "--idle", action="store_true", help="确认应用没有正在执行的任务，允许短暂停服"
    )
    parser.add_argument(
        "--exclude-source",
        action="append",
        default=[],
        help="仅用于 cleanup：保留该已登记源路径的旧副本，可重复指定",
    )
    parser.add_argument(
        "--include-docker",
        action="store_true",
        help="仅用于 cleanup：同时删除已验收的 Docker 旧目录",
    )
    parser.add_argument(
        "--use-existing-verification",
        action="store_true",
        help="仅用于 cleanup：复用已完成的切换校验，不再全量读取内容；仍核对挂载与路径",
    )
    args = parser.parse_args(argv)
    if (
        args.exclude_source or args.include_docker or args.use_existing_verification
    ) and args.action != "cleanup":
        parser.error("清理选项仅用于 cleanup")
    migration = Migration(Path("/var/lib/minimax-storage"))
    if args.action == "check":
        migration.mounted(DATA_MOUNT)
        target = SSD if SSD.exists() else Path("/media/jing/E6205E35205E0D45")
        print(migration.command(["df", "-hT", "/", DATA, target]))
        return
    if args.action in ("stage-models", "stage-caches"):
        migration.stage(
            model_pairs() if args.action == "stage-models" else cache_pairs(), DATA_MOUNT
        )
        print("在线预复制完成；源目录未切换，尚未释放系统盘空间。")
        return
    migration.root()
    migration.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (migration.state / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "apply":
            if not args.idle:
                raise RuntimeError("请先结束当前下载/推理任务，再用 --idle 明确允许停服")
            migration.mounted(DATA_MOUNT)
            migration.guard_sources()
            # 网络只用于本机队列核查，不调用外部服务。
            migration.assert_queue_empty()
            mount = migration.prepare_ssd()
            migration.stage(cache_pairs(), DATA_MOUNT)
            migration.runtime(mount, stage_only=True)
            with migration.stopped_apps():
                pairs = model_pairs() + cache_pairs()
                migration.stage(pairs, DATA_MOUNT, final=True)
                for source, destination in pairs:
                    migration.switch(source, destination, DATA_MOUNT)
                migration.install_user_guards()
                migration.runtime(mount)
            migration.docker(mount)
            print("切换完成；旧副本保留。验收应用并安排重启验证后，再执行 cleanup。")
        elif args.action == "finalize-docker":
            migration.finalize_docker()
        elif args.action == "restore-apps":
            migration.restore_apps()
        elif args.action == "cleanup":
            migration.cleanup(
                exclude_sources=args.exclude_source,
                use_existing_verification=args.use_existing_verification,
            )
            if args.include_docker:
                migration.cleanup_docker()
            print("指定范围内的旧副本清理结束。")
        else:
            for source, record in migration.load().get("binds", {}).items():
                destination = Path(record["destination"])
                migration.mounted(Mount(Path(record["disk"]), record["uuid"], record["fstype"]))
                if not Path(source).samefile(destination):
                    raise RuntimeError(f"挂载失效：{source}")
                print(f"挂载正常：{source} → {destination}")


if __name__ == "__main__":
    main()
