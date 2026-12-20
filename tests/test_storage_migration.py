import json
import os
import subprocess
from contextlib import contextmanager
from io import StringIO

import pytest

from minimax.storage_migration import Migration, Mount, replace_block


def layout(tmp_path):
    source = tmp_path / "project/models"
    source.mkdir(parents=True)
    (source / "model").write_bytes(b"weights")
    disk = tmp_path / "data disk"
    disk.mkdir()
    return source, disk, Mount(disk, "expected", "fuseblk")


class Commands:
    def __init__(self, mount):
        self.mount = mount
        self.calls = []
        self.different = False
        self.fail_copy = False

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        output = ""
        if args[0] == "findmnt":
            output = json.dumps({"filesystems": [self.mount]})
        elif args[0] == "rsync":
            if self.fail_copy:
                raise subprocess.CalledProcessError(23, args)
            if "--dry-run" in args and self.different:
                output = ">fcs....... model\n"
        return subprocess.CompletedProcess(args, 0, output, "")


def commands(disk, **overrides):
    return Commands({"target": str(disk), "uuid": "expected", "fstype": "fuseblk", **overrides})


@pytest.mark.parametrize("bad", [{"uuid": "wrong"}, {"target": "/"}, {"fstype": "ext4"}])
def test_wrong_disk_never_creates_destination_or_copies(tmp_path, bad):
    source, disk, mount = layout(tmp_path)
    run = commands(disk, **bad)
    with pytest.raises(RuntimeError):
        Migration(tmp_path / "state", run=run).stage([(source, disk / "models")], mount)
    assert not (disk / "models").exists()
    assert not any(c[0] == "rsync" for c in run.calls)


def test_symlink_destination_is_rejected(tmp_path):
    source, disk, mount = layout(tmp_path)
    (disk / "models").symlink_to(source, target_is_directory=True)
    with pytest.raises(RuntimeError, match="链接"):
        Migration(tmp_path / "state", run=commands(disk)).stage([(source, disk / "models")], mount)


def test_disk_root_itself_cannot_be_destination(tmp_path):
    source, disk, mount = layout(tmp_path)
    with pytest.raises(RuntimeError):
        Migration(tmp_path / "state", run=commands(disk)).stage([(source, disk)], mount)


def test_copy_failure_preserves_source_and_does_not_mark_verified(tmp_path):
    source, disk, mount = layout(tmp_path)
    run = commands(disk)
    run.fail_copy = True
    migration = Migration(tmp_path / "state", run=run)
    with pytest.raises(subprocess.CalledProcessError):
        migration.stage([(source, disk / "models")], mount)
    assert (source / "model").read_bytes() == b"weights"
    assert not migration.state_file.exists()


def test_ntfs_copy_ignores_unrepresentable_permissions_but_checks_content(tmp_path):
    source, disk, mount = layout(tmp_path)
    run = commands(disk)
    migration = Migration(tmp_path / "state", run=run)
    migration.stage([(source, disk / "models")], mount)
    copy = next(c for c in run.calls if c[0] == "rsync")
    assert "--no-perms" in copy and "--no-owner" in copy and "--no-group" in copy
    assert "--delete" not in copy
    assert not migration.state_file.exists()  # 在线预复制不等于已停写验收。


def test_checksum_difference_cannot_switch_or_delete_source(tmp_path):
    source, disk, mount = layout(tmp_path)
    run = commands(disk)
    run.different = True
    migration = Migration(tmp_path / "state", run=run)
    with pytest.raises(RuntimeError, match="校验"):
        migration.verify_pair(source, disk / "models", mount)
    assert source.exists()


def test_fstab_update_replaces_only_own_block_and_is_idempotent():
    original = "UUID=system / ext4 defaults 0 1\n# user\n"
    first = replace_block(original, "bind", "a b none bind 0 0\n")
    assert replace_block(first, "bind", "a b none bind 0 0\n") == first
    assert original in first
    assert replace_block(first, "bind", "c d none bind 0 0\n").count("a b none") == 0


def test_malformed_managed_block_is_rejected():
    with pytest.raises(RuntimeError):
        replace_block("# BEGIN minimax-storage bind\n", "bind", "x\n")


def test_bind_entry_escapes_paths_and_requires_real_disk(tmp_path):
    source, disk, mount = layout(tmp_path)
    line = Migration.bind_entry(source, disk / "model weights", mount)
    assert "data\\040disk/model\\040weights" in line
    assert "x-systemd.requires-mounts-for=" in line
    assert "nofail" in line
    assert "x-gvfs-hide" in line


def test_switch_mounts_target_from_fstab_for_userspace_options(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    destination = disk / "models"
    destination.mkdir()
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=system / ext4 defaults 0 1\n")
    stub = commands(disk)
    mounted = False

    def run(args, **kwargs):
        nonlocal mounted
        result = stub(args, **kwargs)
        if args == ["mount", str(source)]:
            mounted = True
        return result

    original_samefile = type(source).samefile

    def samefile(path, other):
        if mounted and path == source and other == destination:
            return True
        return original_samefile(path, other)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(type(source), "samefile", samefile)
    migration = Migration(tmp_path / "state", run=run, fstab=fstab)
    migration.switch(source, destination, mount)
    assert ["mount", str(source)] in stub.calls
    assert "x-gvfs-hide" in fstab.read_text()
    assert migration.load()["binds"][str(source)]["phase"] == "mounted"


def test_root_is_required_before_mutating_switch(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    run = commands(disk)
    with pytest.raises(RuntimeError, match="sudo"):
        Migration(tmp_path / "state", run=run).switch(source, disk / "models", mount)
    assert source.exists()
    assert not run.calls


def test_real_rsync_stage_and_checksum_sandbox(tmp_path):
    source, disk, mount = layout(tmp_path)
    (source / "link").symlink_to("model")

    def run(args, **kwargs):
        if args[0] == "findmnt":
            return commands(disk)(args, **kwargs)
        return subprocess.run(args, **kwargs)

    migration = Migration(tmp_path / "state", run=run)
    migration.stage([(source, disk / "models")], mount)
    migration.verify_pair(source, disk / "models", mount)
    assert (disk / "models/model").read_bytes() == b"weights"
    assert (disk / "models/link").is_symlink()
    (disk / "models/model").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="校验"):
        migration.verify_pair(source, disk / "models", mount)


def test_format_wrong_identity_never_calls_mkfs(tmp_path):
    run = commands(tmp_path)
    run.mount = {"target": "/", "uuid": "system", "fstype": "ext4"}
    migration = Migration(tmp_path / "state", run=run)
    with pytest.raises(RuntimeError):
        migration.validate_device({"serial": "wrong", "size": 1024209543168})
    assert not any(c[0].startswith("mkfs") for c in run.calls)


def test_format_correct_size_and_serial_are_both_required(tmp_path):
    migration = Migration(tmp_path / "state")
    with pytest.raises(RuntimeError):
        migration.validate_device({"serial": "MJH305T000789", "size": 512000000000})
    migration.validate_device({"serial": "MJH305T000789", "size": 1024209543168})


def test_cli_requires_idle_before_stopping_services(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration = Migration(tmp_path / "state", run=commands(tmp_path))
    monkeypatch.setattr(module, "Migration", lambda *args, **kwargs: migration)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    with pytest.raises(RuntimeError, match="--idle"):
        module.main(["apply"])
    assert not migration.run.calls


def test_switch_mount_failure_restores_source_and_fstab(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    fstab = tmp_path / "fstab"
    original = "UUID=system / ext4 defaults 0 1\n"
    fstab.write_text(original)
    stub = commands(disk)

    def run(args, **kwargs):
        if args[0] == "mount":
            raise subprocess.CalledProcessError(32, args)
        return stub(args, **kwargs)

    (disk / "models").mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state", run=run, fstab=fstab)
    with pytest.raises(subprocess.CalledProcessError):
        migration.switch(source, disk / "models", mount)
    assert (source / "model").read_bytes() == b"weights"
    assert fstab.read_text() == original
    assert not source.with_name("models.storage-backup").exists()
    assert migration.load()["binds"] == {}


def test_backup_collision_does_not_modify_source_or_config(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    source.with_name("models.storage-backup").mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    run = commands(disk)
    with pytest.raises(RuntimeError, match="备份已存在"):
        Migration(tmp_path / "state", run=run).switch(source, disk / "models", mount)
    assert (source / "model").exists()
    assert all(c[0] == "findmnt" for c in run.calls)


def test_cleanup_checks_mount_uuid_before_removing_any_backup(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    backup = source.with_name("models.storage-backup")
    backup.mkdir()
    (backup / "keep").write_text("keep")
    run = commands(disk, uuid="wrong")
    migration = Migration(tmp_path / "state", run=run)
    migration.save(
        {
            "binds": {
                str(source): {
                    "destination": str(disk / "models"),
                    "backup": str(backup),
                    "uuid": mount.uuid,
                    "disk": str(disk),
                    "fstype": mount.fstype,
                    "phase": "mounted",
                }
            }
        }
    )
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    with pytest.raises(RuntimeError, match="未正确挂载"):
        migration.cleanup()
    assert (backup / "keep").read_text() == "keep"


def test_final_sync_removes_stale_precopy_files(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    partial = source / "download.part"
    partial.write_bytes(b"complete")

    def run(args, **kwargs):
        if args[0] == "findmnt":
            return commands(disk)(args, **kwargs)
        return subprocess.run(args, **kwargs)

    migration = Migration(tmp_path / "state", run=run)
    migration.stage([(source, disk / "models")], mount)
    partial.rename(source / "download")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration.stage([(source, disk / "models")], mount, final=True)
    migration.verify_pair(source, disk / "models", mount)
    assert not (disk / "models/download.part").exists()
    assert (disk / "models/download").read_bytes() == b"complete"


def test_switch_mkdir_failure_restores_renamed_source(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=system / ext4 defaults 0 1\n")
    (disk / "models").mkdir()
    original_mkdir = type(source).mkdir

    def mkdir(path, *args, **kwargs):
        if path == source:
            raise OSError("No space left on device")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(type(source), "mkdir", mkdir)
    migration = Migration(tmp_path / "state", run=commands(disk), fstab=fstab)
    with pytest.raises(OSError, match="No space"):
        migration.switch(source, disk / "models", mount)
    assert (source / "model").read_bytes() == b"weights"
    assert not source.with_name("models.storage-backup").exists()
    assert migration.load()["binds"] == {}


def test_atomic_config_write_rejects_parent_symlink(tmp_path):
    from minimax.storage_migration import atomic_write

    outside = tmp_path / "other-system-directory"
    outside.mkdir()
    parent = tmp_path / "dropin"
    parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="链接"):
        atomic_write(parent / "storage.conf", "[Service]\n")
    assert not (outside / "storage.conf").exists()


def test_successful_mount_with_interrupted_journal_can_finish(tmp_path, monkeypatch):
    source, disk, mount = layout(tmp_path)
    destination = disk / "models"
    destination.mkdir()
    migration = Migration(tmp_path / "state", run=commands(disk))
    migration.save(
        {
            "binds": {
                str(source): {
                    "destination": str(destination),
                    "backup": str(source.with_name("models.storage-backup")),
                    "uuid": mount.uuid,
                    "disk": str(disk),
                    "fstype": mount.fstype,
                    "phase": "switching",
                }
            }
        }
    )
    original_samefile = type(source).samefile

    def samefile(path, other):
        if path == source and other == destination:
            return True
        return original_samefile(path, other)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(type(source), "samefile", samefile)
    migration.switch(source, destination, mount)
    assert migration.load()["binds"][str(source)]["phase"] == "mounted"


def test_docker_partial_stop_does_not_overwrite_initial_running_set(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    disk = tmp_path / "ssd"
    disk.mkdir()
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state")
    migration.save({"docker": {"running": ["A", "B"], "phase": "stopping"}})
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if args[:2] == ["docker", "info"]:
            return json.dumps({"Driver": "overlay2", "DockerRootDir": "/var/lib/docker"})
        if args[:3] == ["docker", "ps", "-q"]:
            return "B\n"
        if args[:2] == ["docker", "stop"]:
            raise RuntimeError("stop failed")
        return ""

    monkeypatch.setattr(migration, "mounted", lambda mount: None)
    monkeypatch.setattr(migration, "command", command)
    original_read = type(disk).read_text

    def read_text(path, *args, **kwargs):
        if str(path) == "/etc/docker/daemon.json":
            return "{}"
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(type(disk), "read_text", read_text)
    # 未完成的 Docker 阶段必须先恢复，不能用残余运行集覆盖最初快照。
    with pytest.raises(RuntimeError):
        migration.docker(Mount(disk, "ssd", "ext4"))
    assert migration.load()["docker"]["running"] == ["A", "B"]


@pytest.mark.parametrize("backup_exists", [True, False])
def test_interrupted_cleanup_resumes_without_comparing_partial_backup(
    tmp_path, monkeypatch, backup_exists
):
    source, disk, mount = layout(tmp_path)
    destination = disk / "models"
    destination.mkdir()
    backup = source.with_name("models.storage-backup")
    if backup_exists:
        backup.mkdir()
        (backup / "partial").write_text("already verified before cleanup")
    migration = Migration(tmp_path / "state", run=commands(disk))
    migration.save(
        {
            "binds": {
                str(source): {
                    "destination": str(destination),
                    "backup": str(backup),
                    "uuid": mount.uuid,
                    "disk": str(disk),
                    "fstype": mount.fstype,
                    "phase": "cleaning",
                    "cleanup_verified": True,
                }
            }
        }
    )
    original_samefile = type(source).samefile
    monkeypatch.setattr(
        type(source),
        "samefile",
        lambda path, other: (
            True if path == source and other == destination else original_samefile(path, other)
        ),
    )
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration.cleanup()
    assert not backup.exists()
    assert migration.load()["binds"][str(source)]["phase"] == "cleaned"
    assert not any(c[0] == "rsync" for c in migration.run.calls)


def test_database_startup_is_retried_and_keeps_initial_container_set(tmp_path, monkeypatch):
    migration = Migration(tmp_path / "state")
    migration.save(
        {
            "docker": {
                "phase": "switched",
                "running": ["A", "B"],
                "images": ["image"],
                "volumes": ["volume"],
                "databases": ["db"],
            }
        }
    )
    calls = []
    readiness = 0

    def command(args, **kwargs):
        nonlocal readiness
        calls.append(args)
        if args[:3] == ["docker", "image", "ls"]:
            return "image\n"
        if args[:3] == ["docker", "volume", "ls"]:
            return "volume\n"
        if "pg_isready" in args:
            readiness += 1
            if readiness < 3:
                raise subprocess.CalledProcessError(1, args)
        if args[:2] == ["docker", "inspect"]:
            return json.dumps(
                {
                    "name": "/database-example",
                    "state": {"Running": True, "Health": {"Status": "healthy"}},
                }
            )
        return ""

    monkeypatch.setattr(migration, "command", command)
    waits = []
    migration.finish_docker(attempts=3, pause=waits.append, clock=lambda: 0)
    assert waits == [2, 2]
    assert ["docker", "start", "A", "B"] in calls
    assert migration.load()["docker"]["phase"] == "verified"
    assert migration.load()["docker"]["running"] == ["A", "B"]


def test_recursive_inventory_detects_changes_inside_allowed_directory(tmp_path):
    from minimax.storage_migration import inventory

    root = tmp_path / "disk"
    folder = root / "$RECYCLE.BIN"
    folder.mkdir(parents=True)
    file = folder / "known"
    file.write_bytes(b"original")
    before = inventory(root)
    file.write_bytes(b"modified")  # 相同长度仍必须识别内容变化。
    assert inventory(root) != before
    (folder / "unknown").write_text("unknown")
    assert len(inventory(root)) > len(before)


def test_wrong_inventory_or_bad_smart_never_formats(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    device = tmp_path / "nvme"
    partition = tmp_path / "nvme-part1"
    monkeypatch.setattr(module, "DEVICE", device)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    manifest = tmp_path / "inventory.json"
    manifest.write_text('[{"path":"known"}]')
    monkeypatch.setattr(module, "TARGET_INVENTORY", manifest)
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if args[0] == "lsblk":
            return json.dumps(
                {
                    "blockdevices": [
                        {
                            "serial": "MJH305T000789",
                            "size": 1024209543168,
                            "children": [
                                {
                                    "type": "part",
                                    "path": str(partition),
                                    "fstype": "ntfs",
                                    "uuid": "E6205E35205E0D45",
                                    "mountpoints": ["/media/jing/E6205E35205E0D45"],
                                }
                            ],
                        }
                    ]
                }
            )
        if args[0] == "smartctl":
            return json.dumps({"smart_status": {"passed": False}})
        raise AssertionError(f"unexpected mutation: {args}")

    migration = Migration(tmp_path / "state")
    monkeypatch.setattr(migration, "command", command)
    monkeypatch.setattr(module, "inventory", lambda root: [{"path": "unknown"}])
    with pytest.raises(RuntimeError, match="内容"):
        migration.prepare_ssd()
    assert not any(c[0] == "smartctl" for c in calls)
    monkeypatch.setattr(module, "inventory", lambda root: [{"path": "known"}])
    with pytest.raises(RuntimeError, match="SMART"):
        migration.prepare_ssd()
    assert not any(c[0] in ("umount", "mkfs.ext4") for c in calls)


def test_runtime_precopy_preserves_hardlinks_across_environment_and_cache(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    source, disk, _ = layout(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    os.link(source / "model", cache / "same")
    mount = Mount(disk, "expected", "ext4")
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)

    def run(args, **kwargs):
        if args[0] == "findmnt":
            return commands(disk, fstype="ext4")(args, **kwargs)
        return subprocess.run(args, **kwargs)

    migration = Migration(tmp_path / "state", run=run)
    monkeypatch.setattr(migration, "runtime_roots", lambda: [source, cache])
    migration.runtime(mount, stage_only=True)
    copied_env = disk / "runtime" / source.relative_to("/") / "model"
    copied_cache = disk / "runtime" / cache.relative_to("/") / "same"
    assert copied_env.read_bytes() == b"weights"
    assert copied_env.stat().st_ino == copied_cache.stat().st_ino
    assert not migration.state_file.exists()


def test_transient_app_definition_is_restored_on_exception(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    monkeypatch.setattr(module, "SERVICES", ("test.service",))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    fragment = tmp_path / "transient.service"
    fragment.write_text("[Service]\nExecStart=/usr/bin/true\n")
    migration = Migration(tmp_path / "state")
    monkeypatch.setattr(migration, "user_runtime", lambda: tmp_path / "run")
    stopped = False
    calls = []

    def systemctl(*args):
        nonlocal stopped
        calls.append(args)
        if "--property=ActiveState" in args:
            return "active\n"
        if "--property=FragmentPath" in args:
            return "\n" if stopped else str(fragment)
        if args[0] == "stop":
            stopped = True
        return ""

    monkeypatch.setattr(migration, "user_systemctl", systemctl)
    with pytest.raises(RuntimeError, match="copy failed"), migration.stopped_apps():
        raise RuntimeError("copy failed")
    assert (tmp_path / "run/systemd/user/test.service").read_text() == fragment.read_text()
    assert ("start", "test.service") in calls
    assert migration.load()["apps_phase"] == "restored"


def test_apply_facade_orders_online_copy_stop_switch_and_docker(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration = Migration(tmp_path / "state")
    monkeypatch.setattr(module, "Migration", lambda *args, **kwargs: migration)
    monkeypatch.setattr(
        module, "model_pairs", lambda: [(tmp_path / "models", tmp_path / "model-copy")]
    )
    monkeypatch.setattr(
        module, "cache_pairs", lambda: [(tmp_path / "cache", tmp_path / "cache-copy")]
    )
    monkeypatch.setattr(
        module,
        "urlopen",
        lambda *args, **kwargs: StringIO('{"queue_running":[],"queue_pending":[]}'),
    )
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    events = []
    monkeypatch.setattr(migration, "mounted", lambda mount: events.append("mounted"))
    mount = Mount(tmp_path, "ssd", "ext4")
    monkeypatch.setattr(migration, "prepare_ssd", lambda: mount)
    monkeypatch.setattr(
        migration,
        "stage",
        lambda pairs, mount, **kw: events.append(("copy", kw.get("final", False))),
    )
    monkeypatch.setattr(
        migration,
        "runtime",
        lambda mount, **kw: events.append(("runtime", kw.get("stage_only", False))),
    )
    monkeypatch.setattr(migration, "switch", lambda *args: events.append("switch"))
    monkeypatch.setattr(migration, "install_user_guards", lambda: events.append("guards"))
    monkeypatch.setattr(migration, "docker", lambda mount: events.append("docker"))

    @contextmanager
    def stopped():
        events.append("stop")
        yield
        events.append("restart")

    monkeypatch.setattr(migration, "stopped_apps", stopped)
    module.main(["apply", "--idle"])
    assert events == [
        "mounted",
        ("copy", False),
        ("runtime", True),
        "stop",
        ("copy", True),
        "switch",
        "switch",
        "guards",
        ("runtime", False),
        "restart",
        "docker",
    ]


@pytest.mark.parametrize("kind", ["stage", "runtime"])
def test_unmounted_old_bind_cannot_delete_only_destination_copy(tmp_path, monkeypatch, kind):
    from minimax import storage_migration as module

    source, disk, _ = layout(tmp_path)
    (source / "model").unlink()  # 已清理备份且 bind 被卸载，只显露空占位目录。
    mount = Mount(disk, "expected", "ext4")
    destination = disk / "models" if kind == "stage" else disk / "runtime" / source.relative_to("/")
    destination.mkdir(parents=True)
    (destination / "model").write_bytes(b"only surviving copy")
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)

    def run(args, **kwargs):
        if args[0] == "findmnt":
            return commands(disk, fstype="ext4")(args, **kwargs)
        return subprocess.run(args, **kwargs)

    migration = Migration(tmp_path / "state", run=run)
    migration.save(
        {
            "binds": {
                str(source): {
                    "destination": str(destination),
                    "backup": str(source.with_name("models.storage-backup")),
                    "disk": str(disk),
                    "uuid": mount.uuid,
                    "fstype": mount.fstype,
                    "phase": "cleaned",
                }
            }
        }
    )
    monkeypatch.setattr(migration, "runtime_roots", lambda: [source])
    with pytest.raises(RuntimeError):
        if kind == "stage":
            migration.stage([(source, destination)], mount, final=True)
        else:
            migration.runtime(mount)
    assert (destination / "model").read_bytes() == b"only surviving copy"


def test_persistent_inode_exhaustion_still_restores_source_first(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    source, disk, mount = layout(tmp_path)
    (disk / "models").mkdir()
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=system / ext4 defaults 0 1\n")
    original_mkdir = type(source).mkdir
    original_atomic = module.atomic_write
    exhausted = False

    def mkdir(path, *args, **kwargs):
        nonlocal exhausted
        if path == source:
            exhausted = True
            raise OSError("No space left on device")
        return original_mkdir(path, *args, **kwargs)

    def atomic(path, *args, **kwargs):
        if exhausted:
            raise OSError("No space left on device")
        return original_atomic(path, *args, **kwargs)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(type(source), "mkdir", mkdir)
    monkeypatch.setattr(module, "atomic_write", atomic)
    migration = Migration(tmp_path / "state", run=commands(disk), fstab=fstab)
    with pytest.raises(OSError, match="No space"):
        migration.switch(source, disk / "models", mount)
    assert (source / "model").read_bytes() == b"weights"


@pytest.mark.parametrize(
    "response", [{}, {"queue_running": []}, {"queue_running": 0, "queue_pending": []}]
)
def test_unknown_queue_response_is_not_treated_as_idle(monkeypatch, response):
    from minimax import storage_migration as module

    monkeypatch.setattr(module, "urlopen", lambda *args, **kwargs: StringIO(json.dumps(response)))
    with pytest.raises(RuntimeError, match="队列"):
        Migration.assert_queue_empty()


def test_queue_is_rechecked_after_ingress_stops_before_comfy_stop(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    monkeypatch.setattr(module, "SERVICES", ("minimax-mobile.service", "minimax-comfyui.service"))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    fragment = tmp_path / "service"
    fragment.write_text("[Service]\nExecStart=/usr/bin/true\n")
    migration = Migration(tmp_path / "state")
    events = []

    def systemctl(*args):
        if "--property=ActiveState" in args:
            return "active"
        if "--property=FragmentPath" in args:
            return str(fragment)
        events.append(args)
        return ""

    def queue():
        events.append(("queue-check",))
        raise RuntimeError("queue became busy")

    monkeypatch.setattr(migration, "user_systemctl", systemctl)
    monkeypatch.setattr(migration, "assert_queue_empty", queue)
    with pytest.raises(RuntimeError, match="became busy"), migration.stopped_apps():
        raise AssertionError("must not enter migration while queue is busy")
    assert events.index(("stop", "minimax-mobile.service")) < events.index(("queue-check",))
    assert ("stop", "minimax-comfyui.service") not in events
    assert ("start", "minimax-mobile.service") in events


@pytest.mark.parametrize("partition_count", [0, 1, 2])
def test_device_probe_explicitly_requests_json_tree(tmp_path, monkeypatch, partition_count):
    from minimax import storage_migration as module

    device = tmp_path / "disk"
    partition = tmp_path / "disk-part1"
    monkeypatch.setattr(module, "DEVICE", device)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    manifest = tmp_path / "inventory.json"
    manifest.write_text('[{"path":"known"}]')
    monkeypatch.setattr(module, "TARGET_INVENTORY", manifest)
    monkeypatch.setattr(module, "inventory", lambda root: [{"path": "known"}])
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if args[0] == "lsblk":
            parts = [
                {
                    "type": "part",
                    "path": str(partition),
                    "fstype": "ntfs",
                    "uuid": "E6205E35205E0D45",
                    "mountpoints": ["/media/jing/E6205E35205E0D45"],
                }
                for _ in range(partition_count)
            ]
            disk = {"serial": "MJH305T000789", "size": 1024209543168, "type": "disk"}
            # 本机 lsblk 未输出 NAME 列时，必须显式 --tree 才提供 children。
            if "--tree" in args:
                disk["children"] = parts
                rows = [disk]
            else:
                rows = [disk, *parts]
            return json.dumps({"blockdevices": rows})
        if args[0] == "smartctl":
            return json.dumps({"smart_status": {"passed": False}})
        raise AssertionError(f"unexpected side effect: {args}")

    migration = Migration(tmp_path / "state")
    monkeypatch.setattr(migration, "command", command)
    with pytest.raises(RuntimeError, match="SMART" if partition_count == 1 else "单分区"):
        migration.prepare_ssd()
    assert not any(c[0] in ("umount", "mkfs.ext4", "mount") for c in calls)


@pytest.mark.parametrize(
    "condition", ["healthy", "critical", "media", "not_passed", "missing", "status", "identity"]
)
def test_smart_probe_requests_only_supported_health_and_identity(tmp_path, monkeypatch, condition):
    from minimax import storage_migration as module

    device = tmp_path / "disk"
    partition = tmp_path / "disk-part1"
    monkeypatch.setattr(module, "DEVICE", device)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    manifest = tmp_path / "inventory.json"
    manifest.write_text('[{"path":"known"}]')
    monkeypatch.setattr(module, "TARGET_INVENTORY", manifest)
    monkeypatch.setattr(module, "inventory", lambda root: [{"path": "known"}])
    healthy = {
        "smartctl": {"exit_status": 0},
        "serial_number": "MJH305T000789",
        "smart_status": {"passed": True},
        "nvme_smart_health_information_log": {"critical_warning": 0, "media_errors": 0},
    }
    if condition == "critical":
        healthy["nvme_smart_health_information_log"]["critical_warning"] = 1
    elif condition == "media":
        healthy["nvme_smart_health_information_log"]["media_errors"] = 1
    elif condition == "not_passed":
        healthy["smart_status"]["passed"] = False
    elif condition == "missing":
        healthy.pop("nvme_smart_health_information_log")
    elif condition == "status":
        healthy["smartctl"]["exit_status"] = 4
    elif condition == "identity":
        healthy["serial_number"] = "OTHER_DEVICE"
    calls = []

    class ReadOnlyBoundary(Exception):
        pass

    def command(args, **kwargs):
        calls.append(args)
        if args[0] == "lsblk":
            return json.dumps(
                {
                    "blockdevices": [
                        {
                            "serial": "MJH305T000789",
                            "size": 1024209543168,
                            "children": [
                                {
                                    "type": "part",
                                    "path": str(partition),
                                    "fstype": "ntfs",
                                    "uuid": "E6205E35205E0D45",
                                    "mountpoints": ["/media/jing/E6205E35205E0D45"],
                                }
                            ],
                        }
                    ]
                }
            )
        if args[0] == "smartctl":
            if "-a" in args:
                raise subprocess.CalledProcessError(
                    4,
                    args,
                    output=json.dumps(
                        {
                            "smartctl": {
                                "exit_status": 4,
                                "messages": [
                                    {
                                        "string": "Read Self-test Log failed: Invalid Field in Command (0x002)",
                                        "severity": "error",
                                    }
                                ],
                            }
                        }
                    ),
                )
            assert args == ["smartctl", "-H", "-A", "-i", "-j", device]
            return json.dumps(healthy)
        if args[0] == "sfdisk":
            return "label: dos\n"
        if args[0] == "umount":
            raise ReadOnlyBoundary
        raise AssertionError(f"unexpected command: {args}")

    migration = Migration(tmp_path / "state")
    monkeypatch.setattr(migration, "command", command)
    with pytest.raises(ReadOnlyBoundary if condition == "healthy" else RuntimeError):
        migration.prepare_ssd()
    if condition == "healthy":
        assert json.loads((migration.state / "ssd-smart.json").read_text()) == healthy
    else:
        assert not any(c[0] == "umount" for c in calls)
    assert not any(c[0] == "mkfs.ext4" for c in calls)


def test_smart_failure_includes_captured_device_diagnostic(tmp_path):
    def run(args, **kwargs):
        assert kwargs["check"] is True
        raise subprocess.CalledProcessError(
            4, args, output='{"error":"Read Self-test Log failed"}', stderr=""
        )

    migration = Migration(tmp_path / "state", run=run)
    with pytest.raises(subprocess.CalledProcessError) as captured:
        migration.command(["smartctl", "-a", "-j", "sandbox"])
    assert "Read Self-test Log failed" in "\n".join(getattr(captured.value, "__notes__", []))


def test_database_dump_failure_does_not_echo_captured_stdout(tmp_path):
    def run(args, **kwargs):
        raise subprocess.CalledProcessError(
            1, args, output="PRIVATE_DATABASE_CONTENT", stderr="dump failed"
        )

    with pytest.raises(subprocess.CalledProcessError) as captured:
        Migration(tmp_path / "state", run=run).command(["docker", "exec", "db", "pg_dumpall"])
    assert not getattr(captured.value, "__notes__", [])


@pytest.mark.parametrize("ready_after,timeout,success", [(180, 600, True), (1000, 6, False)])
def test_container_health_uses_deadline_and_reports_pending_name(
    tmp_path, monkeypatch, ready_after, timeout, success
):
    migration = Migration(tmp_path / "state")
    migration.save(
        {
            "docker": {
                "phase": "switched",
                "running": ["container-id"],
                "images": ["image"],
                "volumes": ["volume"],
                "databases": [],
            }
        }
    )
    now = [0.0]
    calls = []

    def pause(seconds):
        now[0] += seconds

    def command(args, **kwargs):
        calls.append(args)
        if args[:3] == ["docker", "image", "ls"]:
            return "image\n"
        if args[:3] == ["docker", "volume", "ls"]:
            return "volume\n"
        if args[:2] == ["docker", "inspect"]:
            return json.dumps(
                {
                    "name": "/supabase_auth_example",
                    "state": {
                        "Running": True,
                        "Status": "running",
                        "Health": {"Status": "healthy" if now[0] >= ready_after else "starting"},
                    },
                }
            )
        return ""

    monkeypatch.setattr(migration, "command", command)
    if success:
        migration.finish_docker(start=False, timeout=timeout, clock=lambda: now[0], pause=pause)
        assert migration.load()["docker"]["phase"] == "verified"
        assert now[0] >= 180  # 不能沿用原来约两分钟的硬编码循环。
    else:
        with pytest.raises(RuntimeError, match="supabase_auth_example.*starting"):
            migration.finish_docker(start=False, timeout=timeout, clock=lambda: now[0], pause=pause)
        assert migration.load()["docker"]["phase"] == "switched"
        assert now[0] <= timeout
    assert not any(c[:2] == ["docker", "start"] for c in calls)


def test_finalize_only_verifies_new_root_and_never_migrates(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    disk = tmp_path / "ssd"
    disk.mkdir()
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state")
    migration.save({"ssd_uuid": "new-uuid", "docker": {"phase": "switched"}})
    events = []
    monkeypatch.setattr(migration, "mounted", lambda mount: events.append(mount))
    monkeypatch.setattr(migration, "guard_sources", lambda: events.append("binds"))

    def command(args, **kwargs):
        if args[0] == "systemctl":
            return "active\n"
        assert args[:2] == ["docker", "info"]
        return json.dumps({"DockerRootDir": str(disk / "docker"), "Driver": "overlay2"})

    monkeypatch.setattr(migration, "command", command)
    monkeypatch.setattr(migration, "finish_docker", lambda **kwargs: events.append(kwargs))
    migration.finalize_docker()
    assert events == [Mount(disk, "new-uuid", "ext4"), "binds", {"start": False}]


def test_finalize_rejects_old_docker_root_before_marking_complete(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    disk = tmp_path / "ssd"
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state")
    migration.save({"ssd_uuid": "new-uuid", "docker": {"phase": "switched"}})
    monkeypatch.setattr(migration, "mounted", lambda mount: None)
    monkeypatch.setattr(migration, "guard_sources", lambda: None)

    def command(args, **kwargs):
        if args[0] == "systemctl":
            return "active\n"
        assert args[:2] == ["docker", "info"]
        return json.dumps({"DockerRootDir": "/var/lib/docker", "Driver": "overlay2"})

    monkeypatch.setattr(migration, "command", command)
    with pytest.raises(RuntimeError, match="新盘"):
        migration.finalize_docker()
    assert migration.load()["docker"]["phase"] == "switched"


def test_finalize_refuses_socket_activation_when_daemon_is_inactive(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    disk = tmp_path / "ssd"
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state")
    migration.save({"ssd_uuid": "new-uuid", "docker": {"phase": "switched"}})
    monkeypatch.setattr(migration, "mounted", lambda mount: None)
    monkeypatch.setattr(migration, "guard_sources", lambda: None)
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if args[0] == "systemctl":
            return "inactive\n"
        return json.dumps({"DockerRootDir": str(disk / "docker"), "Driver": "overlay2"})

    monkeypatch.setattr(migration, "command", command)
    monkeypatch.setattr(migration, "finish_docker", lambda **kwargs: None)
    with pytest.raises(RuntimeError, match="未运行"):
        migration.finalize_docker()
    assert not any(args[0] == "docker" for args in calls)


def cleanup_layout(tmp_path, monkeypatch):
    """用同文件系统别名模拟 bind，实际 rsync 校验只接触临时数据。"""
    disk = tmp_path / "disk"
    disk.mkdir()
    records = {}
    paths = {}
    for name in ("models", "npm"):
        source = tmp_path / name
        destination = disk / name
        destination.mkdir()
        (destination / "data").write_bytes(b"original")
        backup = source.with_name(name + ".storage-backup")
        backup.mkdir()
        (backup / "data").write_bytes(b"original")
        # 真实 bind 需要 root；同一性判断用临时软链别名覆盖。
        source.symlink_to(destination, target_is_directory=True)
        records[str(source)] = {
            "destination": str(destination),
            "backup": str(backup),
            "uuid": "expected",
            "disk": str(disk),
            "fstype": "ext4",
            "phase": "mounted",
        }
        paths[name] = (source, destination, backup)
    (paths["npm"][1] / "data").write_bytes(b"updated!")

    def run(args, **kwargs):
        if args[0] == "findmnt":
            return commands(disk, fstype="ext4")(args, **kwargs)
        return subprocess.run(args, **kwargs)

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state", run=run)
    migration.save({"binds": records})
    return migration, paths


def test_cleanup_cli_preserves_excluded_changed_backup_and_its_state(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    original = migration.load()["binds"][str(paths["npm"][0])].copy()
    monkeypatch.setattr(module, "Migration", lambda *args, **kwargs: migration)
    module.main(["cleanup", "--exclude-source", str(paths["npm"][0])])
    assert not paths["models"][2].exists()
    assert paths["models"][1].joinpath("data").read_bytes() == b"original"
    assert paths["npm"][2].joinpath("data").read_bytes() == b"original"
    assert paths["npm"][1].joinpath("data").read_bytes() == b"updated!"
    state = migration.load()["binds"]
    assert state[str(paths["models"][0])]["phase"] == "cleaned"
    assert state[str(paths["npm"][0])] == original
    # 同一个受限入口可以幂等重跑，仍保留被排除的目录。
    module.main(["cleanup", "--exclude-source", str(paths["npm"][0])])
    assert paths["npm"][2].is_dir()


def test_cleanup_unknown_exclusion_fails_before_any_deletion(tmp_path, monkeypatch):
    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    original = migration.load()
    with pytest.raises(RuntimeError, match="未登记"):
        migration.cleanup(exclude_sources=[str(tmp_path / "typo")])
    assert all(backup.is_dir() for _, _, backup in paths.values())
    assert migration.load() == original


def test_cleanup_without_exclusion_still_rejects_changed_backup(tmp_path, monkeypatch):
    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="内容校验不一致"):
        migration.cleanup()
    assert paths["npm"][2].joinpath("data").read_bytes() == b"original"
    assert migration.load()["binds"][str(paths["npm"][0])]["phase"] == "mounted"


def test_cleanup_exclusion_flag_rejected_for_other_actions(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    monkeypatch.setattr(module, "Migration", lambda *a, **k: pytest.fail("不应执行操作"))
    with pytest.raises(SystemExit) as exc:
        module.main(["apply", "--idle", "--exclude-source", str(tmp_path)])
    assert exc.value.code == 2


def test_cleanup_discards_only_known_rebuildable_npm_backup(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "NPM_CACHE", paths["npm"][0], raising=False)
    monkeypatch.setattr(module, "Migration", lambda *a, **k: migration)
    module.main(["cleanup"])
    assert all(not backup.exists() for _, _, backup in paths.values())
    assert paths["npm"][1].joinpath("data").read_bytes() == b"updated!"
    record = migration.load()["binds"][str(paths["npm"][0])]
    assert record["phase"] == "cleaned"
    assert record["cleanup_disposable_cache"] is True
    assert not record.get("cleanup_verified")
    module.main(["cleanup"])


def test_disposable_cache_record_cannot_bypass_other_backup_verification(tmp_path, monkeypatch):
    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    state = migration.load()
    record = state["binds"][str(paths["models"][0])]
    record.update(phase="cleaning", cleanup_disposable_cache=True)
    migration.save(state)
    with pytest.raises(RuntimeError, match="缺少清理前校验记录"):
        migration.cleanup()
    assert paths["models"][2].is_dir()


def old_docker_cleanup_layout(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    disk = tmp_path / "ssd"
    destination = disk / "docker"
    destination.mkdir(parents=True)
    (destination / "volume").write_bytes(b"current database")
    old = tmp_path / "old-docker"
    old.mkdir()
    (old / "volume").write_bytes(b"old database")
    config = tmp_path / "daemon.json"
    config.write_text(json.dumps({"data-root": str(destination)}))
    monkeypatch.setattr(module, "SSD", disk)
    monkeypatch.setattr(module, "DOCKER_OLD_ROOT", old, raising=False)
    monkeypatch.setattr(module, "DOCKER_CONFIG", config, raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    migration = Migration(tmp_path / "state")
    migration.save({"ssd_uuid": "new-uuid", "docker": {"phase": "verified"}})
    monkeypatch.setattr(migration, "mounted", lambda mount: None)
    info = {"DockerRootDir": str(destination), "Driver": "overlay2"}
    mounts = [{"target": "/"}]

    def command(args, **kwargs):
        if args[0] == "systemctl":
            return "active\n"
        if args[:3] == ["docker", "--host=unix:///var/run/docker.sock", "info"]:
            return json.dumps(info)
        if args[0] == "findmnt":
            return json.dumps({"filesystems": mounts})
        pytest.fail(f"不应停服或复制：{args}")

    monkeypatch.setattr(migration, "command", command)
    return migration, old, destination, info, mounts


def test_cleanup_old_docker_cli_deletes_only_unused_old_tree(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration, old, destination, _, _ = old_docker_cleanup_layout(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "Migration", lambda *a, **k: migration)
    module.main(["cleanup", "--include-docker"])
    assert not old.exists()
    assert (destination / "volume").read_bytes() == b"current database"
    assert migration.load()["docker"]["old_root_cleanup"] == "cleaned"
    module.main(["cleanup", "--include-docker"])


@pytest.mark.parametrize(
    "condition",
    ["unverified", "active-old-root", "old-submount", "symlink", "config-old-root", "wrong-uuid"],
)
def test_cleanup_old_docker_rejects_unsafe_state(tmp_path, monkeypatch, condition):
    from minimax import storage_migration as module

    migration, old, destination, info, mounts = old_docker_cleanup_layout(tmp_path, monkeypatch)
    if condition == "unverified":
        state = migration.load()
        state["docker"]["phase"] = "switched"
        migration.save(state)
    elif condition == "active-old-root":
        info["DockerRootDir"] = str(old)
    elif condition == "old-submount":
        mounts.append({"target": str(old / "overlay2/merged")})
    elif condition == "symlink":
        (old / "volume").unlink()
        old.rmdir()
        old.symlink_to(destination, target_is_directory=True)
    elif condition == "config-old-root":
        module.DOCKER_CONFIG.write_text(json.dumps({"data-root": str(old)}))
    else:

        def reject_mount(mount):
            raise RuntimeError("磁盘未正确挂载")

        monkeypatch.setattr(migration, "mounted", reject_mount)
    with pytest.raises(RuntimeError):
        migration.cleanup_docker()
    assert old.exists()
    assert (destination / "volume").read_bytes() == b"current database"


def test_cleanup_old_docker_resumes_partial_deletion(tmp_path, monkeypatch):
    migration, old, destination, _, _ = old_docker_cleanup_layout(tmp_path, monkeypatch)
    state = migration.load()
    state["docker"]["old_root_cleanup"] = "cleaning"
    migration.save(state)
    migration.cleanup_docker()
    assert not old.exists()
    assert (destination / "volume").read_bytes() == b"current database"


def test_cleanup_cli_reuses_completed_switch_verification_without_rescanning(tmp_path, monkeypatch):
    from minimax import storage_migration as module

    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "NPM_CACHE", paths["npm"][0])
    monkeypatch.setattr(module, "Migration", lambda *a, **k: migration)
    original_command = migration.command

    def command(args, **kwargs):
        if args[0] == "rsync":
            pytest.fail("用户选择复用已完成的切换校验，不应再扫描内容")
        return original_command(args, **kwargs)

    monkeypatch.setattr(migration, "command", command)
    module.main(["cleanup", "--use-existing-verification"])
    assert all(not backup.exists() for _, _, backup in paths.values())
    record = migration.load()["binds"][str(paths["models"][0])]
    assert record["phase"] == "cleaned"
    assert record["cleanup_verification"] == "at-switch"
    assert not record.get("cleanup_verified")
    assert paths["npm"][1].joinpath("data").read_bytes() == b"updated!"


def test_cleanup_existing_verification_still_rejects_replaced_destination(tmp_path, monkeypatch):
    migration, paths = cleanup_layout(tmp_path, monkeypatch)
    destination = paths["models"][1]
    outside = tmp_path / "outside"
    destination.rename(outside)
    destination.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="链接"):
        migration.cleanup(use_existing_verification=True)
    assert all(backup.is_dir() for _, _, backup in paths.values())


def test_cleanup_old_docker_keeps_cleaned_terminal_state_on_rerun(tmp_path, monkeypatch):
    migration, old, _, _, _ = old_docker_cleanup_layout(tmp_path, monkeypatch)
    migration.cleanup_docker()
    assert not old.exists()
    monkeypatch.setattr(migration, "save", lambda state: pytest.fail("cleaned 终态不应回退或重写"))
    migration.cleanup_docker()
