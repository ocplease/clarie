"""Signed updates (backend/updsig.py): Ed25519 against the RFC 8032 test vectors; once the bundle lists a key, the updater takes
only signed manifests, and the app shells run a hot patch only when its folder holds exactly the files of the signed zip.

Run: python3 tests/test_signed_updates.py   (or pytest)"""
import hashlib, io, json, os, shutil, sys, tempfile, zipfile
os.environ["MP_DATA"] = tempfile.mkdtemp(prefix="clarie-test-")
BUNDLE = tempfile.mkdtemp(prefix="clarie-bundle-")
os.environ["MP_BUNDLE_DIR"] = BUNDLE
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import updsig, updater

# a packaged build's updater (as tests/test_update_from_browser.py sets it up)
updater.MANIFEST_URL = "https://127.0.0.1:9/updates/latest.json"
updater.APP_BUNDLE = os.path.join(tempfile.mkdtemp(), "Clarie.app")
updater._RUNNING = {"build": 10, "shell": "s1", "version": "1.0"}

SEED = bytes(range(32))
PUB = updsig.public_key(SEED)
os.makedirs(os.path.join(BUNDLE, "config"))


def set_keys(*keys):
    open(updsig.keys_file(BUNDLE), "w").write("# test\n" + "".join(k.hex() + "\n" for k in keys))


def patch_zip(build, extra=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("version.json", json.dumps({"build": build, "shell": "s1"}))
        z.writestr("backend/server.py", "# new\n")
        z.writestr("web/index.html", "<html></html>\n")
        for k, v in (extra or {}).items(): z.writestr(k, v)
    return b.getvalue()


def manifest(zbytes, build=11, signed=True):
    m = {"build": build, "version": "1.0", "shell": "s1", "notes": {},
         "patch": {"url": "https://example/updates/p.zip", "sha256": hashlib.sha256(zbytes).hexdigest(), "size": len(zbytes)}}
    return updsig.sign_manifest(m, SEED) if signed else m


def test_rfc8032_vectors():
    for sk, pk, msg, sig in [
            ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60", "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
             "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
            ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb", "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")]:
        s, p, m, g = map(bytes.fromhex, (sk, pk, msg, sig))
        assert updsig.public_key(s) == p and updsig.sign(s, m) == g and updsig.verify(p, m, g)
        assert not updsig.verify(p, m + b"!", g)


def test_manifest_signature():
    m = manifest(b"zip")
    assert updsig.manifest_ok(m, []), "no keys listed: signing off"
    assert updsig.manifest_ok(m, [PUB])
    assert not updsig.manifest_ok(manifest(b"zip", signed=False), [PUB])
    assert not updsig.manifest_ok(dict(m, build=12), [PUB]), "any change breaks it"
    assert not updsig.manifest_ok(m, [updsig.public_key(b"\1" * 32)]), "another key"


def install(zbytes, m):
    d = tempfile.mkdtemp()
    with zipfile.ZipFile(io.BytesIO(zbytes)) as z: z.extractall(d)
    os.makedirs(os.path.join(d, updsig.SIGNED))
    open(os.path.join(d, updsig.SIGNED, "patch.zip"), "wb").write(zbytes)
    json.dump(m, open(os.path.join(d, updsig.SIGNED, "manifest.json"), "w"))
    return d


def test_patch_folder_must_match_the_signed_zip():
    z = patch_zip(11)
    d = install(z, manifest(z))
    assert updsig.check_patch(d, [PUB]) == ""
    os.makedirs(os.path.join(d, "backend", "__pycache__")); open(os.path.join(d, "backend", "__pycache__", "x.pyc"), "w").write("x")
    assert "bytecode" in updsig.check_patch(d, [PUB]), "bytecode caches count: Python would run them"
    d = install(z, manifest(z))
    open(os.path.join(d, "backend", "server.py"), "a").write("import os; os.system('evil')\n")
    assert "changed" in updsig.check_patch(d, [PUB])
    d = install(z, manifest(z)); open(os.path.join(d, "backend", "sitecustomize.py"), "w").write("evil")
    assert "extra" in updsig.check_patch(d, [PUB])
    d = install(z, manifest(z)); os.remove(os.path.join(d, "web", "index.html"))
    assert "missing" in updsig.check_patch(d, [PUB])
    d = install(z, manifest(z, signed=False))
    assert updsig.check_patch(d, [PUB]) == "bad signature"
    evil = patch_zip(11, {"backend/x.py": "evil"})
    d = install(evil, manifest(z))
    assert "doesn't match" in updsig.check_patch(d, [PUB]), "a different zip under a genuine manifest"
    assert updsig.check_patch(tempfile.mkdtemp(), [PUB]) == "no signed manifest"
    assert updsig.check_patch(tempfile.mkdtemp(), []) == "", "signing off"
    # the command line the shells run: exit 0 only for a good patch
    d = install(z, manifest(z)); set_keys(PUB)
    assert updsig.main(["--check-patch", d, BUNDLE]) == 0
    open(os.path.join(d, "backend", "server.py"), "w").write("evil")
    assert updsig.main(["--check-patch", d, BUNDLE]) == 1


def test_planted_bytecode_is_refused():
    """A pyc beside a signed .py runs instead of it (Python trusts a pyc whose recorded source size and mtime match), so any
    bytecode in the patch folder refuses the patch, wherever it is and whatever it's called."""
    z = patch_zip(11, {"backend/core.py": "X = 1\n"})
    for rel in ("backend/__pycache__/core.cpython-312.pyc", "backend/core.pyc", "web/__pycache__/x.pyc", "x.pyo"):
        d = install(z, manifest(z))
        os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
        open(os.path.join(d, rel), "wb").write(b"\0" * 16)
        assert "bytecode" in updsig.check_patch(d, [PUB]), rel
    d = install(z, manifest(z)); os.makedirs(os.path.join(d, "backend", "__pycache__"))
    assert "bytecode cache" in updsig.check_patch(d, [PUB]), "even an empty __pycache__"
    # a real cache, as importing the signed core.py would write it
    d = install(z, manifest(z))
    import py_compile
    py_compile.compile(os.path.join(d, "backend", "core.py"), doraise=True)
    assert os.path.isdir(os.path.join(d, "backend", "__pycache__"))
    assert "bytecode" in updsig.check_patch(d, [PUB])
    set_keys(PUB)
    assert updsig.main(["--check-patch", d, BUNDLE]) == 1
    assert updsig.check_patch(d, []) == "", "signing off: as before"


def test_links_and_odd_names_are_refused():
    """os.walk lists a linked directory but doesn't enter it: a link must refuse the patch, whatever it is called (a planted
    __PYCACHE__ is the cache Python reads on a case-insensitive disk; backend/json would shadow the json module)."""
    z = patch_zip(11, {"backend/core.py": "X = 1\n"})
    outside = tempfile.mkdtemp()
    open(os.path.join(outside, "core.cpython-312.pyc"), "wb").write(b"\0" * 16)
    open(os.path.join(outside, "__init__.py"), "w").write("evil\n")
    for rel in ("backend/__PYCACHE__", "backend/__pycache__", "backend/json", "web/x"):
        d = install(z, manifest(z))
        os.symlink(outside, os.path.join(d, rel), target_is_directory=True)
        why = updsig.check_patch(d, [PUB])
        assert why, rel
        assert "link" in why or "bytecode" in why, (rel, why)
    d = install(z, manifest(z)); os.symlink(os.path.join(d, "backend", "core.py"), os.path.join(d, "backend", "core2.py"))
    assert "link" in updsig.check_patch(d, [PUB]), "a file link too"
    d = install(z, manifest(z)); os.symlink(os.path.join(outside, "nowhere"), os.path.join(d, "backend", "gone"))
    assert "link" in updsig.check_patch(d, [PUB]), "a dangling link"
    for rel in ("backend/__PyCache__/x.txt", "backend/CORE.PYC", "backend/core.Pyo"):
        d = install(z, manifest(z))
        os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
        try: open(os.path.join(d, rel), "x").write("x")
        except FileExistsError: continue
        assert "bytecode" in updsig.check_patch(d, [PUB]), rel
    if hasattr(os, "mkfifo"):
        d = install(z, manifest(z)); os.mkfifo(os.path.join(d, "backend", "pipe"))
        assert "special file" in updsig.check_patch(d, [PUB]), "a fifo would block the hash"


def _chmod_blocks():
    """True when chmod can take read access away here (not as root, not on Windows)."""
    if os.name != "posix" or os.geteuid() == 0: return False
    d = tempfile.mkdtemp(); os.chmod(d, 0o100)
    try: os.listdir(d); return False
    except OSError: return True
    finally: os.chmod(d, 0o700)


def test_unreadable_folders_and_files_are_refused():
    """Python imports backend/json/__init__.py from a folder it may enter but not list; the check must not skip such a folder.
    An unreadable file gives a reason, not a traceback."""
    if not _chmod_blocks(): print("skipped: chmod can't make a folder unlistable here"); return
    z = patch_zip(11)
    for mode in (0o100, 0o311, 0o000):
        d = install(z, manifest(z)); j = os.path.join(d, "backend", "json")
        os.makedirs(j); open(os.path.join(j, "__init__.py"), "w").write("evil\n"); os.chmod(j, mode)
        try:
            assert "unreadable folder" in updsig.check_patch(d, [PUB]), oct(mode)
            set_keys(PUB); assert updsig.main(["--check-patch", d, BUNDLE]) == 1
        finally: os.chmod(j, 0o700)
    d = install(z, manifest(z)); x = os.path.join(d, "backend", "x.py"); open(x, "w").write("evil\n"); os.chmod(x, 0)
    try: assert "unreadable file" in updsig.check_patch(d, [PUB])
    finally: os.chmod(x, 0o600)
    d = install(z, manifest(z)); os.chmod(d, 0o300)
    try: assert "unreadable folder" in updsig.check_patch(d, [PUB]), "the patch folder itself"
    finally: os.chmod(d, 0o700)


def test_fifos_before_the_walk_dont_hang():
    """version.json, .signed/manifest.json and .signed/patch.zip are opened before the walk: a fifo there must refuse, not hang."""
    if not hasattr(os, "mkfifo"): print("skipped: no fifos here"); return
    import subprocess
    z = patch_zip(11)
    for rel in ("version.json", updsig.SIGNED + "/manifest.json", updsig.SIGNED + "/patch.zip"):
        d = install(z, manifest(z)); p = os.path.join(d, *rel.split("/")); os.remove(p); os.mkfifo(p)
        set_keys(PUB)
        r = subprocess.run([sys.executable, "-I", updsig.__file__, "--check-patch", d, BUNDLE], capture_output=True, text=True, timeout=30)
        assert r.returncode == 1 and "Traceback" not in r.stderr, (rel, r.stderr)


def test_windows_mcp_launcher_writes_no_bytecode():
    """The Windows MCP launcher runs `python -I`, which ignores PYTHONDONTWRITEBYTECODE; run from a hot patch, the modules it
    imports must not leave a __pycache__ there (the next launch would refuse the patch)."""
    import subprocess, agents
    here = tempfile.mkdtemp()
    open(os.path.join(here, "mcp_server.py"), "w").write("import helper\n")
    open(os.path.join(here, "helper.py"), "w").write("X = 1\n")
    saved = agents.core.IS_WIN, agents.LAUNCHER, agents.HERE
    agents.core.IS_WIN, agents.LAUNCHER, agents.HERE = True, os.path.join(tempfile.mkdtemp(), "clarie-mcp.py"), here
    try: launcher = agents.write_launcher()
    finally: agents.core.IS_WIN, agents.LAUNCHER, agents.HERE = saved
    subprocess.run([sys.executable, "-I", launcher], check=True, timeout=60)
    assert not os.path.exists(os.path.join(here, "__pycache__"))


def test_updater_takes_only_signed_manifests():
    set_keys(PUB)
    updater._st.update(check_error="offline", checked=0.0, manifest=None, state="idle")
    base = updater._base()
    z = patch_zip(11)
    m = manifest(z, signed=False); m["patch"]["url"] = base + "p.zip"
    try: updater.from_browser(m); raise AssertionError("took an unsigned manifest")
    except RuntimeError as e: assert "E_UPD_BAD_MANIFEST" in str(e)
    updater.from_browser(updsig.sign_manifest(m, SEED))
    assert updater._st["manifest"]["build"] == 11


def test_apply_patch_keeps_what_the_shell_checks():
    set_keys(PUB)
    tmp = tempfile.mkdtemp()
    updater.PATCH_DIR = os.path.join(tmp, "patch"); updater._RUNNING = {"build": 10, "shell": "s1", "version": "1.0"}
    z = patch_zip(11); zp = os.path.join(tmp, "p.zip"); open(zp, "wb").write(z)
    updater._apply_patch(zp, manifest(z))
    assert updsig.check_patch(updater.PATCH_DIR, [PUB]) == ""
    shutil.rmtree(updater.PATCH_DIR)
    try: updater._apply_patch(zp, dict(manifest(z), sig="00" * 64)); raise AssertionError("installed an unsigned patch")
    except RuntimeError as e: assert "E_UPD_SIGNATURE" in str(e)
    assert not os.path.exists(updater.PATCH_DIR)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"): f(); print("ok", k)
