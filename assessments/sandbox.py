"""Talaba kodini ajratilgan muhitda (bubblewrap) ishga tushirish.

Talaba kodi ishonchsiz. Shuning uchun u hech qachon to'g'ridan-to'g'ri ishga tushirilmaydi:

* tarmoq yo'q, boshqa jarayonlar ko'rinmaydi, muhit o'zgaruvchilari (SECRET_KEY, DB_PASSWORD) berilmaydi;
* fayl tizimida faqat o'qish uchun /usr va talabaning o'z fayllari bor. Sayt papkasi, .env, media/ va uy papkalari umuman ulanmaydi;
* yozish faqat xotiradagi vaqtinchalik papkaga, dastur tugashi bilan yo'qoladi;
* protsessor vaqti, xotira, chiqish hajmi va jarayonlar soni cheklangan; yadroning xavfli chaqiruvlari seccomp bilan yopilgan;
* jami xotira va jarayonlar soni cgroup (systemd) bilan cheklanadi: memory_guard().

Biror himoya ishlamasa self_check() SandboxError beradi va tekshiruvchi ishga tushmaydi: himoyasiz ishlatish yo'li yo'q.
"""
import ctypes
import errno
import json
import os
import platform
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

SYSTEM_PATH = "/usr/local/bin:/usr/bin"
MEMORY_MB = 256
OUTPUT_BYTES = 256 * 1024
BUILD_FILE_BYTES = 64 * 1024 * 1024
BUILD_SECONDS = 20
PROCESSES = 256


class SandboxError(Exception):
    """Muhitning o'zi ishlamadi. Talabaning xatosi emas, bunday ishga baho qo'yilmaydi."""


@dataclass
class Result:
    status: str            # ok, error, timeout, output
    out: str = ""
    err: str = ""
    ms: int = 0


# ------------------------------------------------------------------ seccomp (x86_64)
_ARCH = 0xC000003E
_DENIED = (
    101, 155, 161, 165, 166, 167, 168, 169, 175, 176,       # ptrace, pivot_root, chroot, mount, umount2, swapon/off, reboot, init/delete_module
    246, 248, 249, 250, 272, 298, 303, 304, 308,            # kexec_load, add_key, request_key, keyctl, unshare, perf_event_open, *_handle_at, setns
    310, 311, 313, 320, 321, 323,                           # process_vm_*, finit_module, kexec_file_load, bpf, userfaultfd
    425, 426, 427, 428, 429, 430, 431, 432, 433, 442,       # io_uring_*, open_tree, move_mount, fsopen, fsconfig, fsmount, fspick, mount_setattr
)
_CLONE, _CLONE3, _SOCKET = 56, 435, 41
_CLONE_NEW = 0x7E020080                                     # CLONE_NEW{USER,PID,NET,NS,IPC,UTS,CGROUP,TIME}


def seccomp_program():
    """Klassik BPF filtri. clone3 ENOSYS qaytaradi, shunda libc bayroqlari tekshiriladigan clone'ga o'tadi."""
    load, jeq, jge, jset, ret = 0x20, 0x15, 0x35, 0x45, 0x06
    allow, kill = 0x7FFF0000, 0x80000000

    def fail(code):
        return 0x00050000 | code

    def op(code, k, yes=0, no=0):
        return struct.pack("HBBI", code, yes, no, k)

    rows = [op(load, 4), op(jeq, _ARCH, 1, 0), op(ret, kill), op(load, 0), op(jge, 0x40000000, 0, 1), op(ret, fail(errno.EPERM))]
    for nr in _DENIED:
        rows += [op(jeq, nr, 0, 1), op(ret, fail(errno.EPERM))]
    rows += [op(jeq, _CLONE3, 0, 1), op(ret, fail(errno.ENOSYS))]
    rows += [op(jeq, _CLONE, 0, 4), op(load, 16), op(jset, _CLONE_NEW, 0, 1), op(ret, fail(errno.EPERM)), op(ret, allow)]
    rows += [op(jeq, _SOCKET, 0, 5), op(load, 16)]          # faqat unix, inet, inet6: vsock va netlink tarmoq ajratilganda ham xavfli
    rows += [op(jeq, socket.AF_UNIX, 3, 0), op(jeq, socket.AF_INET, 2, 0), op(jeq, socket.AF_INET6, 1, 0), op(ret, fail(errno.EPERM))]
    return b"".join(rows + [op(ret, allow)])


# ------------------------------------------------------------------ Tillar
def _which(*names):
    """Faqat /usr ichidagi dastur: muhitga boshqa papka ulanmaydi."""
    for name in names:
        for folder in SYSTEM_PATH.split(":"):
            found = shutil.which(name, path=folder)
            if found and os.path.realpath(found).startswith("/usr/"):
                return found
    return None


def python():
    return _which(f"python3.{sys.version_info.minor}", "python3")


def _python_run(entry, files):
    return [python(), "-B", f"./{entry}"]


def _node_run(entry, files):
    return [_which("node"), f"--max-old-space-size={MEMORY_MB}", f"./{entry}"]


def _cpp_build(entry, files):
    here = os.path.dirname(entry)
    return [_which("g++"), "-O2", "-std=c++17", "-o", "/out/program", *(f"./{p}" for p in files if _is_cpp(p) and os.path.dirname(p) == here)]


def _is_cpp(path):
    return path.endswith((".cpp", ".cc"))


def _java_build(entry, files):
    return [_which("javac"), "-J-Xmx256m", "-encoding", "UTF-8", "-d", "/out", *(f"./{p}" for p in files if p.endswith(".java"))]


def _java_run(entry, files):
    package = ""
    for line in files[entry].splitlines():
        if line.strip().startswith("package "):
            package = line.strip()[8:].split(";")[0].strip() + "."
            break
    return [_which("java"), f"-Xmx{MEMORY_MB}m", "-XX:+UseSerialGC", "-XX:TieredStopAtLevel=1", "-cp", "/out", package + Path(entry).stem]


@dataclass(frozen=True)
class Language:
    extensions: tuple
    tools: tuple
    run: object
    build: object = None
    limit_address_space: bool = True        # node va java virtual manzilni ko'p band qiladi: ularda heap va cgroup chegarasi ishlaydi
    extra_code: bool = True                 # test kodi talaba faylining oxiriga qo'shila oladimi


LANGUAGES = {
    "python": Language((".py",), ("python3",), _python_run),
    "javascript": Language((".js",), ("node",), _node_run, limit_address_space=False),
    "cpp": Language((".cpp", ".cc"), ("g++",), lambda entry, files: ["/out/program"], _cpp_build, extra_code=False),
    "java": Language((".java",), ("java", "javac"), _java_run, _java_build, limit_address_space=False, extra_code=False),
}


def available_languages():
    return [key for key, lang in LANGUAGES.items() if all(_which(tool) for tool in lang.tools)]


# ------------------------------------------------------------------ Ishga tushirish
def _mounts():
    args = ["--ro-bind", "/usr", "/usr"]
    for name in ("bin", "sbin", "lib", "lib32", "lib64"):
        path = f"/{name}"
        if os.path.islink(path):
            args += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for path in ("/etc/alternatives", "/etc/ld.so.cache", *map(str, Path("/etc").glob("java-*"))):
        if os.path.exists(path):
            args += ["--ro-bind", path, path]
    return args


def _limits(cpu, file_bytes, address_space):
    import resource                             # Windows'da yo'q, sayt esa u yerda ham ochilishi kerak

    def apply():
        def cap(kind, soft, hard=None):
            resource.setrlimit(kind, (soft, hard or soft))

        cap(resource.RLIMIT_CORE, 0)
        cap(resource.RLIMIT_CPU, cpu, cpu + 1)
        cap(resource.RLIMIT_FSIZE, file_bytes)
        cap(resource.RLIMIT_NOFILE, 256)
        cap(resource.RLIMIT_NPROC, PROCESSES)
        if address_space:
            cap(resource.RLIMIT_AS, address_space)
        with open("/proc/self/oom_score_adj", "w") as f:       # xotira tugasa saytning emas, shu jarayon to'xtatiladi
            f.write("1000")
    return apply


def _adopt_orphans():
    """Talaba dasturidan qolgan jarayonlar init'ga emas, shu tekshiruvchiga o'tadi, shunda ularning tugashini kutish mumkin."""
    ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)         # PR_SET_CHILD_SUBREAPER


def _reap(seconds=20):
    """Oldingi dastur ochgan hamma jarayon tugaguncha kutadi: aks holda ular keyingi talabaning chegarasini yeb qo'yadi."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if not pid:
            time.sleep(0.005)
    raise SandboxError("To'xtatilgan dastur jarayonlari tugamadi")


def _text(path, limit):
    with open(path, "rb") as f:
        return f.read(limit).decode("utf-8", errors="replace").replace("\x00", "\ufffd")


def _execute(command, src, out, stdin="", *, seconds, wall, build=False, address_space=0):
    bwrap = shutil.which("bwrap", path=SYSTEM_PATH)
    if not bwrap:
        raise SandboxError("bubblewrap o'rnatilmagan: sudo apt install bubblewrap")
    if platform.machine() != "x86_64":
        raise SandboxError(f"seccomp filtri faqat x86_64 uchun yozilgan, bu server: {platform.machine()}")
    file_bytes = BUILD_FILE_BYTES if build else OUTPUT_BYTES
    with tempfile.TemporaryDirectory(prefix="kod-io-") as io_dir, tempfile.TemporaryFile() as rules:
        rules.write(seccomp_program())
        rules.seek(0)
        paths = [os.path.join(io_dir, name) for name in ("in", "out", "err")]
        with open(paths[0], "wb") as f:
            f.write(stdin.encode("utf-8", errors="replace"))
        argv = [
            bwrap, "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
            "--uid", "65534", "--gid", "65534", "--hostname", "sandbox", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            *_mounts(), "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/work", "--tmpfs", "/work",
            "--ro-bind", src, "/src", "--bind" if build else "--ro-bind", out, "/out", "--chdir", "/work", "--remount-ro", "/",
            "--seccomp", str(rules.fileno()),
            "/bin/sh", "-c", 'cp -r /src/. /work/ && exec "$@"', "sh", *command,
        ]
        env = {"PATH": SYSTEM_PATH + ":/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
        _adopt_orphans()
        started, late = time.monotonic(), False
        with open(paths[0], "rb") as fin, open(paths[1], "wb") as fout, open(paths[2], "wb") as ferr:
            process = subprocess.Popen(argv, stdin=fin, stdout=fout, stderr=ferr, env=env, cwd="/", pass_fds=(rules.fileno(),),
                                       preexec_fn=_limits(seconds, file_bytes, address_space))
            try:
                code = process.wait(timeout=wall)
            except subprocess.TimeoutExpired:
                late = True
            finally:
                process.kill()                      # pid namespace bilan birga ichidagi hamma jarayon ham to'xtaydi
                code = process.wait()
        ms = int((time.monotonic() - started) * 1000)
        _reap()
        big = any(os.path.getsize(p) >= OUTPUT_BYTES for p in paths[1:])
        out_text, err_text = _text(paths[1], OUTPUT_BYTES), _text(paths[2], 8000)
    if err_text.startswith("bwrap: "):
        raise SandboxError(err_text.strip()[:500])
    if late or code in (128 + signal.SIGXCPU, 128 + signal.SIGKILL) and ms >= seconds * 900:
        status = "timeout"
    elif big or code == 128 + signal.SIGXFSZ:
        status = "output"
    else:
        status = "ok" if code == 0 else "error"
    return Result(status, out_text, err_text, ms)


def _safe(path):
    parts = path.split("/")
    return bool(path) and "\\" not in path and "\x00" not in path and not any(p in ("", ".", "..") for p in parts)


class Program:
    """Talabaning fayllari: bir marta yoziladi va (kerak bo'lsa) yig'iladi, keyin har bir test uchun toza muhitda ishga tushadi.

    with Program("python", {"main.py": "..."}, "main.py") as p: p.build(); p.run("2 3")
    """

    def __init__(self, language, files, entry):
        self.key, self.lang, self.entry = language, LANGUAGES[language], entry
        self.files = {path: text for path, text in files.items() if _safe(path)}

    def __enter__(self):
        if self.key not in available_languages():
            raise SandboxError(f"Serverda bu til o'rnatilmagan: {self.key}")
        self._dir = tempfile.TemporaryDirectory(prefix="kod-")
        self.src, self.out = os.path.join(self._dir.name, "src"), os.path.join(self._dir.name, "out")
        os.mkdir(self.src)
        os.mkdir(self.out)
        for path, text in self.files.items():
            self._write(path, text)
        return self

    def __exit__(self, *exc):
        self._dir.cleanup()

    def _write(self, path, text):
        target = Path(self.src, path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", errors="replace")
        except OSError:                             # "a" fayli va "a/b.py" bir vaqtda kelgan arxiv
            if path == self.entry:
                raise SandboxError("Asosiy faylni yozib bo'lmadi") from None

    def build(self):
        """None yoki yig'ish xatosi (Result)."""
        if not self.lang.build:
            return None
        result = _execute(self.lang.build(self.entry, self.files), self.src, self.out, seconds=BUILD_SECONDS, wall=BUILD_SECONDS + 5, build=True)
        return None if result.status == "ok" else result

    def run(self, stdin="", extra="", seconds=2):
        self._write(self.entry, self.files[self.entry] + (f"\n\n{extra}\n" if extra else ""))
        space = (MEMORY_MB + 64) * 1024 * 1024 if self.lang.limit_address_space else 0
        return _execute(self.lang.run(self.entry, self.files), self.src, self.out, stdin, seconds=seconds, wall=seconds + 2, address_space=space)


# ------------------------------------------------------------------ Himoyani tekshirish
_PROBE = r"""
import ctypes, json, os, socket, sys
bad = []
def blocked(name, action):
    try:
        action()
    except (OSError, ValueError):
        return
    bad.append(name)
def connect(address):
    s = socket.socket()
    s.settimeout(1)
    s.connect(address)
secret, port = json.loads(sys.stdin.readline())
blocked("tashqi tarmoq", lambda: connect(("1.1.1.1", 53)))
blocked("server tarmog'i", lambda: connect(("127.0.0.1", port)))
for path in secret:
    blocked("fayl " + path, lambda: os.stat(path))
blocked("/usr ga yozish", lambda: open("/usr/kod-sinov", "w"))
blocked("/src ga yozish", lambda: open("/src/kod-sinov", "w"))
blocked("vsock", lambda: socket.socket(40, socket.SOCK_STREAM))
libc = ctypes.CDLL(None, use_errno=True)
if libc.unshare(0x10000000) == 0:
    bad.append("unshare")
if len([p for p in os.listdir("/proc") if p.isdigit()]) > 4:
    bad.append("boshqa jarayonlar")
if set(os.environ) - {"PATH", "HOME", "LANG", "LC_ALL", "PYTHONIOENCODING", "PWD", "OLDPWD", "SHLVL", "_"}:
    bad.append("muhit o'zgaruvchilari")
print(json.dumps(bad))
"""


def self_check(secret_paths=()):
    """Har bir himoyani haqiqatda sinaydi; bittasi ishlamasa SandboxError."""
    if os.geteuid() == 0:
        raise SandboxError("Tekshiruvchini root bilan ishga tushirmang: jarayonlar soni chegarasi root'ga ta'sir qilmaydi")
    if not python():
        raise SandboxError("/usr ichida python3 topilmadi")
    paths = [str(p) for p in secret_paths if os.path.exists(p)] + ["/etc/passwd", "/home", "/root", "/var"]
    with socket.socket() as server:                 # server ichidagi baza va Redis'ga ulanib bo'lmasligini shu port ko'rsatadi
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with Program("python", {"main.py": _PROBE}, "main.py") as program:
            result = program.run(json.dumps([paths, server.getsockname()[1]]), seconds=5)
        try:
            bad = json.loads(result.out)
        except ValueError:
            raise SandboxError(f"Sinov dasturi ishlamadi: {result.status} {result.err.strip()[-300:]}") from None
    if bad:
        raise SandboxError("Himoya ishlamadi: " + ", ".join(bad))
    with Program("python", {"main.py": "while True: pass"}, "main.py") as program:
        if program.run(seconds=1).status != "timeout":
            raise SandboxError("Vaqt chegarasi ishlamadi")
    with Program("python", {"main.py": "x = bytearray(1024 ** 3)"}, "main.py") as program:
        if program.run(seconds=5).status == "ok":
            raise SandboxError("Xotira chegarasi ishlamadi")


def _cgroup_limit(controller, v2_name, v1_name, root="/sys/fs/cgroup", listing="/proc/self/cgroup"):
    """Shu jarayon yoki uning ota guruhlaridagi eng kichik chegara; yo'q bo'lsa None."""
    found = []
    for line in Path(listing).read_text().splitlines():
        _, names, path = line.split(":", 2)
        if names == "":
            bases, name = [Path(root), Path(root, "unified")], v2_name
        elif controller in names.split(","):
            bases, name = [Path(root, controller)], v1_name
        else:
            continue
        for base in bases:
            group = base / path.lstrip("/")
            for folder in [group, *group.parents]:
                if not folder.is_relative_to(base):
                    break
                try:
                    value = (folder / name).read_text().strip()
                except OSError:
                    continue
                if value.isdigit() and int(value) < 2 ** 60:       # v1 da "cheksiz" juda katta son bo'lib turadi
                    found.append(int(value))
    return min(found, default=None)


def memory_guard():
    """Jami xotira va jarayonlar soni cgroup bilan cheklanganmi. Bitta jarayon chegarasi yetmaydi: dastur ko'p jarayon ochishi mumkin."""
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    memory = _cgroup_limit("memory", "memory.max", "memory.limit_in_bytes")
    tasks = _cgroup_limit("pids", "pids.max", "pids.max")
    if memory is None or memory >= total:
        raise SandboxError("Jami xotira cheklanmagan. Tekshiruvchini deploy/ditalim-kod.service orqali ishga tushiring (MemoryMax)")
    if tasks is None or tasks > 2000:
        raise SandboxError("Jarayonlar soni cheklanmagan. Tekshiruvchini deploy/ditalim-kod.service orqali ishga tushiring (TasksMax)")
