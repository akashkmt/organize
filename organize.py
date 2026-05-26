"""
File Organizer Tool
-------------------
Organizes files in a folder by type, date, and naming patterns.
Originals are kept safe by COPYING into a new "_Organized" folder next to the source.
Only after you confirm "keep" are the originals deleted.

Run:  python organize.py
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration: file type buckets and pattern rules
# ---------------------------------------------------------------------------

FILE_TYPE_MAP: dict[str, tuple[str, ...]] = {
    "Images":        (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".svg", ".heic", ".ico"),
    "Screenshots":   (),  # detected by name, not extension
    "Videos":        (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg"),
    "Music":         (".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus"),
    "Documents":     (".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".tex"),
    "Spreadsheets":  (".xls", ".xlsx", ".csv", ".tsv", ".ods"),
    "Presentations": (".ppt", ".pptx", ".odp", ".key"),
    "Archives":      (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"),
    "Code":          (".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".cpp", ".c", ".h", ".cs", ".go",
                      ".rs", ".rb", ".php", ".html", ".css", ".scss", ".sh", ".ps1", ".bat", ".sql",
                      ".json", ".xml", ".yaml", ".yml", ".toml", ".ipynb"),
    "Executables":   (".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".appimage"),
    "Ebooks":        (".epub", ".mobi", ".azw", ".azw3"),
    "Fonts":         (".ttf", ".otf", ".woff", ".woff2"),
    "Design":        (".psd", ".ai", ".xd", ".fig", ".sketch"),
}

# Custom word boundary: matches start/end of string OR non-alphanumeric separator
# (including _ and -, which Python's \b treats as word characters).
_S = r"(?:^|(?<=[^A-Za-z0-9]))"   # before — start or non-alnum behind
_E = r"(?=$|[^A-Za-z0-9])"        # after  — end or non-alnum ahead

# Each pattern: (subfolder_name, regex). First match wins. Matched against the
# file's lowercase stem (name without extension).
PATTERN_RULES: list[tuple[str, re.Pattern]] = [
    ("Bills",         re.compile(_S + r"(?:bill|invoice|receipt|payment)" + _E)),
    ("Salary",        re.compile(_S + r"(?:salary|payslip|pay[\s_-]?slip|paystub|wages)" + _E)),
    ("Bank",          re.compile(_S + r"(?:bank|statement|transaction|account)" + _E)),
    ("Tax",           re.compile(_S + r"(?:tax|itr|form[\s_-]?16|gst|vat|tds)" + _E)),
    ("Notes",         re.compile(_S + r"(?:note|notes|todo|memo|jot)" + _E)),
    ("Books",         re.compile(_S + r"(?:book|chapter|ebook|novel)" + _E)),
    ("Scripts",       re.compile(_S + r"(?:script|automation|macro)" + _E)),
    ("Resumes",       re.compile(_S + r"(?:resume|cv|curriculum)" + _E)),
    ("Reports",       re.compile(_S + r"(?:report|analysis|summary)" + _E)),
    ("Tickets",       re.compile(_S + r"(?:ticket|boarding|reservation|booking)" + _E)),
    ("Certificates",  re.compile(_S + r"(?:certificate|certification|diploma|degree)" + _E)),
    ("IDs",           re.compile(_S + r"(?:passport|aadhaar|aadhar|pan|license|licence|id[\s_-]?card)" + _E)),
    ("Contracts",     re.compile(_S + r"(?:contract|agreement|nda|mou)" + _E)),
    ("Meetings",      re.compile(_S + r"(?:meeting|minutes|mom|standup|sync)" + _E)),
    ("Screenshots",   re.compile(_S + r"(?:screenshot|screen[\s_-]?shot|snip|capture|scrnsh|scr\d)" + _E)),
]

DATE_IN_NAME = re.compile(
    r"(?P<y>20\d{2})[-_.]?(?P<m>1[0-2]|0?[1-9])[-_.]?(?P<d>3[01]|[12]\d|0?[1-9])"
)

# ---------------------------------------------------------------------------
# Small console helpers (no extra libraries)
# ---------------------------------------------------------------------------

class C:
    R = "\033[0m"; B = "\033[1m"; DIM = "\033[2m"
    RED = "\033[31m"; GRN = "\033[32m"; YEL = "\033[33m"
    BLU = "\033[34m"; MAG = "\033[35m"; CYN = "\033[36m"

def header(text: str) -> None:
    bar = "═" * (len(text) + 4)
    print(f"\n{C.CYN}{bar}\n  {C.B}{text}{C.R}{C.CYN}\n{bar}{C.R}")

def info(msg: str)  -> None: print(f"{C.BLU}  ›{C.R} {msg}")
def ok(msg: str)    -> None: print(f"{C.GRN}  ✓{C.R} {msg}")
def warn(msg: str)  -> None: print(f"{C.YEL}  ⚠{C.R} {msg}")
def err(msg: str)   -> None: print(f"{C.RED}  ✗{C.R} {msg}")

def ask(prompt: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{C.MAG}?{C.R} {prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(0)
    return ans or (default or "")

def ask_yes_no(prompt: str, default: bool = True) -> bool:
    d = "Y/n" if default else "y/N"
    while True:
        a = ask(f"{prompt} ({d})").lower()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False
        warn("Please answer y or n.")

def ask_choice(prompt: str, options: list[str], default: int = 1) -> int:
    print(f"{C.MAG}?{C.R} {prompt}")
    for i, opt in enumerate(options, 1):
        marker = "•" if i == default else " "
        print(f"    {marker} {i}) {opt}")
    while True:
        a = ask(f"Pick 1-{len(options)}", str(default))
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a)
        warn("Invalid choice.")

# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------

def detect_type_bucket(path: Path) -> str:
    """Return the top-level bucket name for a file (Images, Music, ...)."""
    name = path.name.lower()
    stem = path.stem.lower()
    ext = path.suffix.lower()

    # Screenshots heuristic — looks like one regardless of extension
    if ext in FILE_TYPE_MAP["Images"]:
        if re.search(_S + r"(?:screenshot|screen[\s_-]?shot|snip|capture|scrnsh)" + _E, name):
            return "Screenshots"

    for bucket, exts in FILE_TYPE_MAP.items():
        if ext in exts:
            return bucket
    return "Other"

def detect_pattern(path: Path, content_check: bool) -> str | None:
    """Return a pattern subfolder name like 'Bills' or None."""
    stem = path.stem.lower()
    for label, rx in PATTERN_RULES:
        if rx.search(stem):
            return label

    if content_check and path.suffix.lower() in (".txt", ".md"):
        try:
            sample = path.read_text(errors="ignore")[:2000].lower()
            for label, rx in PATTERN_RULES:
                if rx.search(sample):
                    return label
        except Exception:
            pass
    return None

def file_date(path: Path) -> datetime:
    """Best-effort date for a file: try filename, fall back to mtime."""
    m = DATE_IN_NAME.search(path.name)
    if m:
        try:
            return datetime(int(m["y"]), int(m["m"]), int(m["d"]))
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime)

def file_hash(path: Path, chunk: int = 1 << 16) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def collect_files(root: Path, recurse: bool) -> list[Path]:
    if recurse:
        return [p for p in root.rglob("*") if p.is_file()]
    return [p for p in root.iterdir() if p.is_file()]

def plan_moves(files: list[Path], content_check: bool) -> dict[Path, Path]:
    """Map each source file to its target relative path (within _Organized)."""
    plan: dict[Path, Path] = {}
    for f in files:
        bucket = detect_type_bucket(f)
        pattern = detect_pattern(f, content_check)

        if bucket == "Screenshots":
            day = file_date(f).strftime("%Y-%m-%d")
            target_dir = Path(bucket) / day
        elif pattern and pattern != bucket:
            # Pattern within its natural bucket (e.g. Documents/Bills)
            target_dir = Path(bucket) / pattern
        else:
            target_dir = Path(bucket)

        plan[f] = target_dir / f.name
    return plan

def detect_duplicates(files: list[Path], method: str) -> dict[str, list[Path]]:
    """Group files that look like duplicates. method: 'hash', 'name_size', 'both'."""
    groups: dict[str, list[Path]] = defaultdict(list)
    for f in files:
        try:
            size = f.stat().st_size
        except OSError:
            continue
        if method == "name_size":
            key = f"{f.name.lower()}|{size}"
        elif method == "hash":
            try:
                key = file_hash(f)
            except OSError:
                continue
        else:  # both — group by hash but key includes name
            try:
                key = f"{file_hash(f)}|{f.name.lower()}"
            except OSError:
                continue
        groups[key].append(f)
    return {k: v for k, v in groups.items() if len(v) > 1}

# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def unique_target(target: Path) -> Path:
    """If target exists, append (1), (2), ... so we never overwrite."""
    if not target.exists():
        return target
    i = 1
    while True:
        candidate = target.with_name(f"{target.stem} ({i}){target.suffix}")
        if not candidate.exists():
            return candidate
        i += 1

def execute_plan(plan: dict[Path, Path], dest_root: Path) -> list[dict]:
    """Copy files according to plan. Returns a log of {src, dst}."""
    log = []
    for src, rel_dst in plan.items():
        target = unique_target(dest_root / rel_dst)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        log.append({"src": str(src), "dst": str(target)})
    return log

# ---------------------------------------------------------------------------
# Summary (markdown + tree)
# ---------------------------------------------------------------------------

def build_tree(root: Path) -> str:
    lines = [f"{root.name}/"]
    def walk(d: Path, prefix: str):
        entries = sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        for i, e in enumerate(entries):
            last = i == len(entries) - 1
            branch = "└── " if last else "├── "
            lines.append(f"{prefix}{branch}{e.name}{'/' if e.is_dir() else ''}")
            if e.is_dir():
                walk(e, prefix + ("    " if last else "│   "))
    walk(root, "")
    return "\n".join(lines)

def write_summary(dest_root: Path, source: Path, log: list[dict],
                  duplicates: dict[str, list[Path]]) -> Path:
    summary = dest_root / "ORGANIZATION_SUMMARY.md"
    by_folder: dict[str, list[str]] = defaultdict(list)
    for entry in log:
        rel = Path(entry["dst"]).relative_to(dest_root)
        by_folder[str(rel.parent)].append(rel.name)

    lines = [
        "# Organization Summary",
        "",
        f"- **Source:** `{source}`",
        f"- **Organized into:** `{dest_root}`",
        f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Files organized:** {len(log)}",
        "",
        "## Folder Tree",
        "",
        "```",
        build_tree(dest_root),
        "```",
        "",
        "## Files by Folder",
        "",
    ]
    for folder in sorted(by_folder):
        lines.append(f"### `{folder}/`  ({len(by_folder[folder])} files)")
        for name in sorted(by_folder[folder]):
            lines.append(f"- {name}")
        lines.append("")

    if duplicates:
        lines.extend(["## Duplicates Detected", ""])
        for i, group in enumerate(duplicates.values(), 1):
            lines.append(f"**Group {i}** ({len(group)} copies):")
            for f in group:
                lines.append(f"- `{f}`")
            lines.append("")

    summary.write_text("\n".join(lines), encoding="utf-8")
    return summary

# ---------------------------------------------------------------------------
# Undo support
# ---------------------------------------------------------------------------

def save_undo(dest_root: Path, log: list[dict], originals_deleted: bool) -> None:
    (dest_root / ".undo.json").write_text(
        json.dumps({"log": log, "originals_deleted": originals_deleted}, indent=2),
        encoding="utf-8",
    )

def run_undo() -> None:
    header("Undo Last Organization")
    path = ask("Path to the _Organized folder you want to undo")
    root = Path(path).expanduser().resolve()
    undo_file = root / ".undo.json"
    if not undo_file.exists():
        err("No .undo.json found in that folder.")
        return

    data = json.loads(undo_file.read_text(encoding="utf-8"))
    log = data["log"]
    info(f"Found {len(log)} file operations to undo.")

    if data["originals_deleted"]:
        if not ask_yes_no("Originals were deleted earlier. Restore them back to source?", True):
            return
        restored = 0
        for entry in log:
            src, dst = Path(entry["src"]), Path(entry["dst"])
            if dst.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                if not src.exists():
                    shutil.copy2(dst, src)
                    restored += 1
        ok(f"Restored {restored} files to original locations.")

    if ask_yes_no(f"Delete the organized folder '{root.name}'?", True):
        shutil.rmtree(root)
        ok("Organized folder deleted.")

# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def run_organize() -> None:
    header("File Organizer")

    # 1. Source folder
    while True:
        raw = ask("Folder to organize (full path)")
        source = Path(raw).expanduser().resolve()
        if source.is_dir():
            break
        err("Not a valid folder. Try again.")

    recurse = ask_yes_no("Include files in sub-folders too?", False)

    # 2. Pattern detection mode
    pc_choice = ask_choice(
        "Pattern detection mode:",
        ["Filename only (fast)", "Filename + content for .txt/.md (smarter)"],
        default=1,
    )
    content_check = pc_choice == 2

    # 3. Collect files & plan
    info("Scanning files...")
    files = collect_files(source, recurse)
    if not files:
        warn("No files found. Nothing to do.")
        return
    ok(f"Found {len(files)} files.")

    plan = plan_moves(files, content_check)

    # 4. Duplicate detection
    duplicates: dict[str, list[Path]] = {}
    if ask_yes_no("Detect duplicate files?", True):
        d_choice = ask_choice(
            "Duplicate detection method:",
            ["File hash (most accurate, slower)", "Name + size (faster)", "Both (hash + name)"],
            default=2,
        )
        method = {1: "hash", 2: "name_size", 3: "both"}[d_choice]
        info("Hashing files..." if method != "name_size" else "Comparing names/sizes...")
        duplicates = detect_duplicates(files, method)
        if duplicates:
            warn(f"Found {len(duplicates)} duplicate group(s).")
        else:
            ok("No duplicates found.")

    # 5. Preview
    header("Preview")
    folder_counts: dict[Path, int] = defaultdict(int)
    for rel in plan.values():
        folder_counts[rel.parent] += 1
    for folder, count in sorted(folder_counts.items(), key=lambda x: str(x[0])):
        print(f"  {C.CYN}{folder}{C.R}  →  {count} file(s)")
    print()

    if not ask_yes_no("Proceed with this plan?", True):
        info("Cancelled. Originals untouched.")
        return

    # 6. Execute (always copy first — originals stay safe)
    dest_root = source.parent / f"{source.name}_Organized"
    if dest_root.exists():
        if not ask_yes_no(f"'{dest_root.name}' already exists. Remove and recreate?", False):
            err("Aborted to keep existing organized folder.")
            return
        shutil.rmtree(dest_root)
    dest_root.mkdir(parents=True)

    info(f"Copying files into: {dest_root}")
    log = execute_plan(plan, dest_root)
    ok(f"Copied {len(log)} files.")

    # 7. Summary
    summary_path = write_summary(dest_root, source, log, duplicates)
    ok(f"Summary written: {summary_path.name}")
    save_undo(dest_root, log, originals_deleted=False)

    # 8. Final confirmation — keep or revert
    header("Review")
    print(f"  Open the folder and inspect: {C.B}{dest_root}{C.R}")
    print(f"  Read the summary:            {C.B}{summary_path}{C.R}\n")

    decision = ask_choice(
        "What do you want to do now?",
        [
            "Keep organized copy, DELETE originals",
            "Keep both (organized copy + originals)",
            "REVERT — delete the organized folder, keep originals",
        ],
        default=2,
    )

    if decision == 1:
        if ask_yes_no("Are you sure you want to permanently delete the originals?", False):
            deleted = 0
            for entry in log:
                src = Path(entry["src"])
                try:
                    src.unlink()
                    deleted += 1
                except OSError:
                    pass
            ok(f"Deleted {deleted} original files.")
            save_undo(dest_root, log, originals_deleted=True)
        else:
            info("Originals kept. Both copies now exist.")
    elif decision == 2:
        ok("Both copies kept.")
    else:
        shutil.rmtree(dest_root)
        ok("Reverted. Organized folder deleted. Originals untouched.")

def main() -> None:
    print(f"{C.B}{C.CYN}\n  📁 File Organizer{C.R}{C.DIM}  —  organize, dedupe, summarize{C.R}")
    choice = ask_choice(
        "What do you want to do?",
        ["Organize a folder", "Undo a previous organization", "Exit"],
        default=1,
    )
    if choice == 1:
        run_organize()
    elif choice == 2:
        run_undo()
    else:
        info("Bye.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
