"""Signed updates: Ed25519 signatures on the update manifest, and the check that a hot patch on disk is exactly what was signed.

Why: a hot patch is Python and HTML that runs inside Clarie with its screen-recording and microphone permissions. Its folder
(~/Library/Application Support/Clarie/patch, %LOCALAPPDATA%\\Clarie\\patch) is writable by any program the user runs, and the
manifest's sha256 values only prove a file matches a manifest from the same server. So:

- publish.sh (and .github/workflows/publish-windows.yml, which runs it on CI for Windows) signs the manifest (latest.json,
  latest-windows.json) with the release key just before upload: "sig" is the signature of the manifest's canonical JSON
  without "sig". The manifest lists each file's sha256, so it covers the files. package.sh / windows/package.ps1 only write
  the unsigned manifest.
- updater.py takes a manifest only with a valid signature, and after unpacking a patch keeps the signed manifest and the zip
  next to it (patch/.signed/).
- Before running a hot patch, the app shell runs THIS FILE FROM THE BUNDLE (never the patch's copy) with --check-patch: the
  manifest's signature, the zip's sha256, and every file in the patch folder against the zip. Anything else: the shell deletes
  the patch and runs the bundle.

Limit: the check runs before launch, and the patch folder stays writable by the user afterwards. So signing protects against a
tampered download or update server and against a patch folder changed while Clarie was closed, but not fully against a program
already running as the user, which could swap a file between the check and its import (see check_patch).

The public keys come from config/update-keys.txt in the bundle (the signed .app / the install folder), not from the patch.
While that file lists no key, signing is off and everything works as before; once a key is listed, unsigned updates are refused.

Release key: python3 backend/updsig.py genkey <file> writes a new private key (keep it secret, out of the repository) and prints
the public key for config/update-keys.txt. publish.sh signs with the key file named by UPDATE_SIGNING_KEY; publish-windows.yml
writes the UPDATE_SIGNING_KEY repository secret (the key file's content) to a temp file and passes that.

Ed25519 here is the RFC 8032 reference algorithm in pure Python (the bundled Python has no crypto package). Verifying takes a few
milliseconds; signing (release machines only) is not constant-time, which doesn't matter for an offline key."""
import hashlib, json, os, stat, sys, zipfile

# ------------------------------------------------------------------ Ed25519 (RFC 8032, section 5.1 / 6)
_p = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _p - 2, _p) % _p
_I = pow(2, (_p - 1) // 4, _p)


def _sha512(b): return hashlib.sha512(b).digest()


def _add(P, Q):
    A, B = (P[1] - P[0]) * (Q[1] - Q[0]) % _p, (P[1] + P[0]) * (Q[1] + Q[0]) % _p
    C, D = 2 * P[3] * Q[3] * _d % _p, 2 * P[2] * Q[2] % _p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _p, G * H % _p, F * G % _p, E * H % _p)


def _mul(s, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1: Q = _add(Q, P)
        P = _add(P, P); s >>= 1
    return Q


def _equal(P, Q):
    return (P[0] * Q[2] - Q[0] * P[2]) % _p == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _p == 0


def _recover_x(y, sign):
    if y >= _p: return None
    x2 = (y * y - 1) * pow(_d * y * y + 1, _p - 2, _p)
    if x2 == 0: return None if sign else 0
    x = pow(x2, (_p + 3) // 8, _p)
    if (x * x - x2) % _p != 0: x = x * _I % _p
    if (x * x - x2) % _p != 0: return None
    if (x & 1) != sign: x = _p - x
    return x


_gy = 4 * pow(5, _p - 2, _p) % _p
_gx = _recover_x(_gy, 0)
_G = (_gx, _gy, 1, _gx * _gy % _p)


def _compress(P):
    zi = pow(P[2], _p - 2, _p)
    x, y = P[0] * zi % _p, P[1] * zi % _p
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s):
    if len(s) != 32: return None
    y = int.from_bytes(s, "little"); sign = y >> 255; y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _p)


def _secret_expand(seed):
    h = _sha512(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8; a |= 1 << 254
    return a, h[32:]


def public_key(seed):
    a, _ = _secret_expand(seed)
    return _compress(_mul(a, _G))


def sign(seed, msg):
    a, prefix = _secret_expand(seed)
    A = _compress(_mul(a, _G))
    r = int.from_bytes(_sha512(prefix + msg), "little") % _L
    R = _compress(_mul(r, _G))
    h = int.from_bytes(_sha512(R + A + msg), "little") % _L
    return R + int.to_bytes((r + h * a) % _L, 32, "little")


def verify(public, msg, sig):
    if len(public) != 32 or len(sig) != 64: return False
    A = _decompress(public); R = _decompress(sig[:32])
    if A is None or R is None: return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _L: return False
    h = int.from_bytes(_sha512(sig[:32] + public + msg), "little") % _L
    return _equal(_mul(s, _G), _add(R, _mul(h, A)))


# ------------------------------------------------------------------ manifests
def canonical(manifest):
    """The bytes that are signed: the manifest without "sig", keys sorted, no spaces, UTF-8."""
    m = {k: v for k, v in manifest.items() if k != "sig"}
    return json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_manifest(manifest, seed):
    return dict(manifest, sig=sign(seed, canonical(manifest)).hex())


def keys_file(bundle_dir):
    return os.path.join(bundle_dir, "config", "update-keys.txt")


def load_keys(bundle_dir):
    """Public keys (hex) listed in the bundle's config/update-keys.txt; [] = signing not set up."""
    try: lines = open(keys_file(bundle_dir), encoding="utf-8").read().splitlines()
    except OSError: return []
    out = []
    for l in lines:
        l = l.split("#", 1)[0].strip()
        if l:
            try:
                k = bytes.fromhex(l)
                if len(k) == 32: out.append(k)
            except ValueError: pass
    return out


def manifest_ok(manifest, keys):
    """True when signing is off (no keys) or the manifest carries a valid signature by one of the keys."""
    if not keys: return True
    if not isinstance(manifest, dict): return False
    try: sig = bytes.fromhex(str(manifest.get("sig") or ""))
    except ValueError: return False
    msg = canonical(manifest)
    return any(verify(k, msg, sig) for k in keys)


# ------------------------------------------------------------------ the hot patch on disk
SIGNED = ".signed"          # patch/.signed/manifest.json + patch/.signed/patch.zip, kept by updater.py


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def _not_plain(p):
    """Why entry p can't be part of a patch, or "": links, junctions and other reparse points, fifos, devices. A linked folder
    would bring in files the check never sees, and opening a fifo would hang the check (and the app's launch with it)."""
    try: st = os.lstat(p)
    except OSError as e: return f"unreadable entry in the patch: {p} ({e.strerror})"
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:      # FILE_ATTRIBUTE_REPARSE_POINT (Windows)
        return f"link in the patch: {p}"
    if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)): return f"special file in the patch: {p}"
    return ""


def _regular(p):
    """"" when p is a plain file (checked before it is opened), else why not."""
    if not os.path.lexists(p): return f"missing: {p}"
    why = _not_plain(p)
    return why or ("" if os.path.isfile(p) else f"not a file: {p}")


def _listing(patch_dir):
    """{relative path: sha256} of every file in the patch folder except .signed/, or a str: why the folder can't be trusted.
    Every folder must list: Python finds backend/json/__init__.py in a folder it may enter but not list (chmod 0100, or an
    NTFS ACL with traverse but no list), so a folder this check can't read would hide files that still get imported."""
    found, todo = {}, [patch_dir]
    while todo:
        root = todo.pop()
        try: names = sorted(os.listdir(root))
        except OSError as e: return f"unreadable folder in the patch: {root} ({e.strerror})"
        for n in names:
            if root == patch_dir and n == SIGNED: continue
            p = os.path.join(root, n)
            # Python would run a planted __pycache__/x.cpython-3xx.pyc in place of the signed x.py (a pyc whose recorded source
            # size and mtime match is used without reading the source). Nothing legitimate writes bytecode here: the release
            # zips leave it out and the shells run the backend with PYTHONDONTWRITEBYTECODE. So any bytecode refuses the patch.
            # Names compare case-insensitively: on APFS and NTFS __PYCACHE__ is the folder Python reads.
            low = n.lower()
            if low == "__pycache__": return f"bytecode cache in the patch: {p}"
            if low.endswith((".pyc", ".pyo")): return f"bytecode in the patch: {p}"
            why = _not_plain(p)
            if why: return why
            if os.path.isdir(p): todo.append(p); continue
            try: found[os.path.relpath(p, patch_dir).replace(os.sep, "/")] = _sha256_file(p)
            except OSError as e: return f"unreadable file in the patch: {p} ({e.strerror})"
    return found


def check_patch(patch_dir, keys):
    """"" when the patch folder holds exactly the files of a signed patch zip (or signing is off), else why not.

    What this proves: the files are the ones the release key signed, at the moment of the check. It stops a tampered download
    or update server, and a patch folder changed while Clarie wasn't running. What it can't stop: the folder stays writable by
    the user, so a program already running as the user can swap a file after this check and before the backend imports it
    (some modules are imported late). Closing that needs the checked files run from where the user can't write, or a check
    at import time."""
    if not keys: return ""
    try: return _check(patch_dir, keys)
    except (OSError, ValueError, zipfile.BadZipFile) as e: return f"patch can't be read: {e}"


def _check(patch_dir, keys):
    sd = os.path.join(patch_dir, SIGNED)
    mpath, zpath, vpath = os.path.join(sd, "manifest.json"), os.path.join(sd, "patch.zip"), os.path.join(patch_dir, "version.json")
    if _regular(mpath): return "no signed manifest"
    try: m = json.load(open(mpath, encoding="utf-8"))
    except (OSError, ValueError): return "no signed manifest"
    if not manifest_ok(m, keys): return "bad signature"
    want = ((m.get("patch") or {}).get("sha256") or "").lower()
    if _regular(zpath) or _sha256_file(zpath) != want: return "patch zip doesn't match the manifest"
    why = _regular(vpath)
    if why: return "no version.json" + ("" if why.startswith("missing") else f" ({why})")
    try:
        v = json.load(open(vpath, encoding="utf-8"))
        if int(v.get("build") or 0) != int(m.get("build") or -1): return "version.json doesn't match the manifest"
    except (OSError, ValueError, TypeError, AttributeError): return "no version.json"
    expected = {}
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            if info.is_dir(): continue
            expected[info.filename] = hashlib.sha256(z.read(info)).hexdigest()
    found = _listing(patch_dir)
    if isinstance(found, str): return found
    if found != expected:
        extra = sorted(set(found) - set(expected)); missing = sorted(set(expected) - set(found))
        changed = sorted(k for k in set(found) & set(expected) if found[k] != expected[k])
        return f"patch folder differs from the signed zip (extra {extra[:3]}, missing {missing[:3]}, changed {changed[:3]})"
    return ""


def main(argv):
    if len(argv) >= 3 and argv[0] == "--check-patch":
        # app shells: updsig.py --check-patch <patch dir> <bundle dir>; exit 0 = run the patch, 1 = don't
        why = check_patch(argv[1], load_keys(argv[2]))
        if why: print("hot patch refused:", why, file=sys.stderr)
        return 1 if why else 0
    if len(argv) == 2 and argv[0] == "genkey":
        if os.path.exists(argv[1]): print("refusing to overwrite", argv[1], file=sys.stderr); return 2
        seed = os.urandom(32)
        fd = os.open(argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f: f.write(seed.hex() + "\n")
        print(public_key(seed).hex()); return 0
    if len(argv) == 2 and argv[0] == "pubkey":
        print(public_key(bytes.fromhex(open(argv[1]).read().strip())).hex()); return 0
    if len(argv) == 3 and argv[0] == "sign-manifest":
        # release scripts: updsig.py sign-manifest <manifest.json> <key file>  (signs the file in place)
        seed = bytes.fromhex(open(argv[2]).read().strip())
        m = json.load(open(argv[1], encoding="utf-8"))
        with open(argv[1], "w", encoding="utf-8") as f: json.dump(sign_manifest(m, seed), f, indent=2, ensure_ascii=False)
        return 0
    print(__doc__.split("\n\n")[0] + "\nusage: updsig.py --check-patch <patch> <bundle> | genkey <file> | pubkey <file> | "
          "sign-manifest <manifest> <key file>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
