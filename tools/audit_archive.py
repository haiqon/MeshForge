"""Safe archive audit: lists entries, flags unsafe paths, native binaries, provider/network code.
Never extracts executable content into the project; optional safe extraction to a target dir."""
import collections, hashlib, json, re, sys, zipfile, stat, os, pathlib

UNSAFE_NATIVE = {"pyd", "dll", "so", "dylib", "exe", "node"}
NET_PATTERNS = [r"requests\.", r"urllib", r"httpx", r"socket\.", r"api_key", r"tripo", r"meshy", r"hunyuan", r"openai", r"anthropic", r"comfyui", r"subprocess", r"\bexec\(", r"\beval\("]

def is_unsafe(info):
    n = info.filename
    if n.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", n):
        return "absolute"
    parts = re.split(r"[\/]", n)
    if ".." in parts:
        return "traversal"
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return "symlink"
    return None

def audit(path):
    z = zipfile.ZipFile(path)
    infos = z.infolist()
    rep = {"archive": str(path), "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
           "entries": len(infos), "uncompressed_bytes": sum(i.file_size for i in infos),
           "unsafe": [], "native": [], "ext": {}, "pattern_hits": {}, "top_dirs": {}}
    ext = collections.Counter(); tops = collections.Counter()
    for i in infos:
        u = is_unsafe(i)
        if u: rep["unsafe"].append([i.filename, u])
        base = i.filename.rsplit("/", 1)[-1]
        e = base.rsplit(".", 1)[-1].lower() if "." in base else ""
        ext[e] += 1
        tops["/".join(i.filename.split("/")[:3])] += 1
        if e in UNSAFE_NATIVE: rep["native"].append(i.filename)
        if e == "py" and i.file_size < 2_000_000:
            txt = z.read(i).decode("utf-8", "replace")
            for p in NET_PATTERNS:
                k = len(re.findall(p, txt, re.I))
                if k: rep["pattern_hits"].setdefault(p, []).append([i.filename, k])
    rep["ext"] = dict(ext.most_common()); rep["top_dirs"] = dict(tops.most_common(60))
    return rep

def safe_extract(path, dest, only_suffixes=(".py", ".md", ".txt", ".toml", ".json", ".cfg")):
    dest = pathlib.Path(dest).resolve(); dest.mkdir(parents=True, exist_ok=True)
    z = zipfile.ZipFile(path); n = 0
    for i in z.infolist():
        if i.is_dir() or is_unsafe(i) or not i.filename.lower().endswith(only_suffixes) or "LICENSE" in i.filename and False:
            if not i.filename.split("/")[-1].upper().startswith("LICENSE"):
                continue
        t = (dest / i.filename).resolve()
        if not str(t).startswith(str(dest)): continue
        t.parent.mkdir(parents=True, exist_ok=True); t.write_bytes(z.read(i)); n += 1
    return n

if __name__ == "__main__":
    r = audit(sys.argv[1])
    if len(sys.argv) > 3 and sys.argv[2] == "--extract-text":
        r["extracted_text_files"] = safe_extract(sys.argv[1], sys.argv[3])
    print(json.dumps(r, indent=1, ensure_ascii=False))
