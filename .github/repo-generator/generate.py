#!/usr/bin/env python3
"""Render a new chapter repository from a "New chapter repository" issue form.

Reads the GitHub `issues` event payload, validates the form answers, writes the
new repository's files to --out and writes workflow step outputs. Validation
errors go to <meta>/error.md and non-fatal problems to <meta>/warnings.md so the
workflow can post them on the issue. Standard library only.

Local dry run:
    python generate.py --event event.json --out /tmp/new-repo --meta /tmp/meta
"""
from __future__ import annotations

import argparse
import io
import json
import mimetypes
import os
import re
import shutil
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date
from pathlib import Path
from string import Template
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # template repository root
TEMPLATES = HERE / "templates"

# Issue-form headings. These must match the `label:` values in
# .github/ISSUE_TEMPLATE/new-chapter-repo.yml.
FIELDS = {
    "repo_name": "Repository name",
    "visibility": "Visibility",
    "chapter": "Chapter number",
    "chapter_title": "Chapter title",
    "folder": "Figure folder name",
    "fig_number": "Figure number",
    "fig_title": "Figure title",
    "description": "Figure description",
    "figure_files": "Figure files",
    "code_files": "Code files",
    "input_files": "Input data files",
    "intermediate_files": "Intermediate data files",
    "final_files": "Final data files",
    "outputs": "Expected output image paths",
    "install": "Installation and run instructions",
    "authors": "Authors",
    "version": "Version",
    "doi": "DOI",
    "keywords": "Keywords",
    "license": "License",
    "holder": "Copyright holder",
    "language": "Code language",
    "scripts": "Scripts",
    "related": "Related repositories",
    "datasets": "Input data sources",
    "links": "Additional links",
}
REQUIRED = ["repo_name", "chapter", "chapter_title", "folder", "fig_number",
            "fig_title", "description", "authors", "license"]

# SPDX id -> GitHub licenses API key
LICENSES = {"Apache-2.0": "apache-2.0", "MIT": "mit", "BSD-3-Clause": "bsd-3-clause",
            "CC-BY-4.0": "cc-by-4.0", "CC0-1.0": "cc0-1.0"}

REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# Same two patterns as .github/workflows/validate.yml
FOLDER_RES = (re.compile(r"^fig[0-9]{2}_[0-9]{2}$"), re.compile(r"^fig[0-9]{2}_[a-z0-9_]+$"))
ORCID_RE = re.compile(r"^(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])$")
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
               "image/svg+xml": ".svg", "image/webp": ".webp"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
ARCHIVE_EXTS = (".zip", ".tar.gz", ".tgz", ".tar")

# Upload field -> destination folder inside the figure folder.
UPLOADS = [
    ("figure_files", "figure"),
    ("code_files", "code"),
    ("input_files", "data/input_data"),
    ("intermediate_files", "data/intermediate_data"),
    ("final_files", "data/final_data"),
]
MAX_FILE_BYTES = 100 * 1024 * 1024   # GitHub rejects pushes with files over 100 MB
WARN_FILE_BYTES = 50 * 1024 * 1024   # GitHub warns above 50 MB
MAX_TOTAL_BYTES = 1024 * 1024 * 1024  # cap on everything extracted, against zip bombs
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}

# Shared template files copied verbatim into every new repository.
COPY_VERBATIM = [
    ".gitignore",
    ".github/workflows/validate.yml",
    "data/README.md",
    "data/figsXX_YY_HH_KK_etc/final_data/README.md",
    "data/figsXX_YY_HH_KK_etc/input_data/README.md",
    "data/figsXX_YY_HH_KK_etc/intermediate_data/README.md",
    "data/figsXX_YY_HH_KK_etc/intermediate_data/intermediate_data.yml",
    "env/README.md",
    "src/README.md",
]
# Figure-folder files written by build(); uploads never overwrite these.
GENERATED = ["README.md", "LICENSE", "CITATION.cff", "code/code.yml",
             "data/input_data/input_data.yml", "figure/figure.yml"]
# Figure-folder files copied from the example figure folder.
FIGURE_EXAMPLE = "fig99_01"
COPY_FIGURE = [
    "data/final_data/README.md",
    "data/input_data/README.md",
    "data/intermediate_data/README.md",
    "data/intermediate_data/intermediate_data.yml",
]


class FormError(Exception):
    pass


# ----------------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------------
def parse_form(body: str) -> dict[str, str]:
    """Split an issue-form body ("### Label\\n\\nvalue" sections) into {key: value}."""
    parts = re.split(r"^### (.+?)[ \t]*$", body.replace("\r\n", "\n"), flags=re.M)
    by_label = {}
    for i in range(1, len(parts) - 1, 2):
        value = parts[i + 1].strip()
        by_label[parts[i].strip()] = "" if value == "_No response_" else value
    return {key: by_label.get(label, "") for key, label in FIELDS.items()}


def table(text: str, ncols: int) -> list[list[str]]:
    """Parse `a | b | c` lines into rows padded to ncols."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("|")]
        if len(cells) > ncols:  # extra pipes belong to the last column
            cells = cells[: ncols - 1] + [" | ".join(cells[ncols - 1:])]
        rows.append(cells + [""] * (ncols - len(cells)))
    return rows


def lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def is_url(s: str) -> bool:
    return bool(re.match(r"^https?://\S+$", s))


# ----------------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------------
def validate(f: dict[str, str]) -> dict:
    errors: list[str] = []
    for key in REQUIRED:
        if not f[key]:
            errors.append(f"**{FIELDS[key]}** is required.")

    if f["repo_name"] and not REPO_RE.match(f["repo_name"]):
        errors.append("**Repository name** may only contain letters, digits, `.`, `_` and `-`.")

    visibility = f["visibility"] or "public"
    if visibility not in ("public", "private"):
        errors.append("**Visibility** must be `public` or `private`.")

    chapter = None
    if f["chapter"]:
        if f["chapter"].isdigit() and 1 <= int(f["chapter"]) <= 99:
            chapter = int(f["chapter"])
        else:
            errors.append("**Chapter number** must be a whole number between 1 and 99.")

    folder = f["folder"]
    if folder:
        if not any(r.match(folder) for r in FOLDER_RES):
            errors.append(f"**Figure folder name** `{folder}` must look like `fig03_04` or `fig03_descriptive_name` (lowercase).")
        elif chapter is not None and folder[3:5] != f"{chapter:02d}":
            errors.append(f"**Figure folder name** must start with `fig{chapter:02d}_` to match chapter {chapter}.")

    if f["license"] and f["license"] not in LICENSES:
        errors.append(f"**License** must be one of: {', '.join(LICENSES)}.")

    doi = f["doi"].removeprefix("https://doi.org/")
    if doi and not DOI_RE.match(doi):
        errors.append(f"**DOI** `{doi}` doesn't look like a DOI (e.g. `10.5281/zenodo.1234567`).")

    authors = []
    for i, (family, given, affiliation, orcid) in enumerate(table(f["authors"], 4), 1):
        if not family or not given:
            errors.append(f"**Authors** line {i}: family and given names are required.")
            continue
        author = {"family-names": family, "given-names": given}
        if affiliation:
            author["affiliation"] = affiliation
        if orcid:
            m = ORCID_RE.match(orcid)
            if m:
                author["orcid"] = f"https://orcid.org/{m.group(1)}"
            else:
                errors.append(f"**Authors** line {i}: ORCID `{orcid}` should look like `0000-0002-1825-0097`.")
        authors.append(author)
    if f["authors"] and not authors and not errors:
        errors.append("**Authors**: add at least one `Family | Given | Affiliation | ORCID` line.")

    def check_urls(rows, cols, field):
        for i, row in enumerate(rows, 1):
            for c in cols:
                if row[c] and not is_url(row[c]):
                    errors.append(f"**{FIELDS[field]}** line {i}: `{row[c]}` is not an http(s) URL.")

    related = table(f["related"], 3)
    check_urls(related, [1], "related")
    datasets = table(f["datasets"], 6)
    check_urls(datasets, [2, 3], "datasets")
    links = table(f["links"], 2)
    check_urls(links, [1], "links")
    for i, (label, url) in enumerate(links, 1):
        if not url:
            errors.append(f"**Additional links** line {i}: use `label | URL`.")

    if errors:
        raise FormError("\n".join(f"- {e}" for e in errors))

    keywords = ["IPCC", "AR7", "WG1", "figure"]
    for k in (k.strip() for k in f["keywords"].split(",")):
        if k and k.lower() not in (x.lower() for x in keywords):
            keywords.append(k)

    return {
        **f,
        "visibility": visibility,
        "chapter": chapter,
        "doi": doi,
        "version": f["version"] or "1.0.0",
        "language": f["language"] or "Python",
        "authors": authors,
        "holder": f["holder"] or ", ".join(f"{a['given-names']} {a['family-names']}" for a in authors),
        "keywords": keywords,
        "scripts": table(f["scripts"], 3),
        "related": related,
        "datasets": datasets,
        "links": links,
        "outputs": lines(f["outputs"]),
    }


# ----------------------------------------------------------------------------
# Network helpers
# ----------------------------------------------------------------------------
def http_get(url: str, token: str | None = None, accept: str | None = None) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "chapter-repo-generator"})
    if accept:
        req.add_header("Accept", accept)
    if token:
        # Unredirected: don't forward the token to the storage host a URL redirects to.
        req.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read(), resp.headers.get_content_type()


def license_text(spdx: str, holder: str, token: str | None) -> str:
    try:
        data, _ = http_get(f"https://api.github.com/licenses/{LICENSES[spdx]}", token,
                           "application/vnd.github+json")
        body = json.loads(data)["body"]
    except (urllib.error.URLError, KeyError, ValueError) as exc:
        if spdx == "Apache-2.0":  # bundled with the template
            return (ROOT / FIGURE_EXAMPLE / "LICENSE").read_text(encoding="utf-8")
        raise RuntimeError(f"Could not fetch the {spdx} license text from the GitHub API: {exc}") from exc
    return (body.replace("[year]", str(date.today().year))
                .replace("[fullname]", holder))


# ----------------------------------------------------------------------------
# Uploaded files (issue attachments)
# ----------------------------------------------------------------------------
def attachment_links(text: str) -> list[tuple[str, str]]:
    """Return (url, name hint) for each attachment or URL in a form field, in order.

    GitHub inserts dropped files as `[name.zip](url)`, images as `![name](url)`
    or `<img alt="..." src="url">`; bare URLs pasted by hand are accepted too.
    """
    found: list[tuple[int, str, str]] = []
    for m in re.finditer(r"!?\[([^\]]*)\]\((https?://[^)\s]+)\)", text):
        found.append((m.start(), m.group(2), m.group(1)))
    for m in re.finditer(r"<img\b[^>]*>", text, flags=re.I):
        src = re.search(r"""src\s*=\s*["']([^"']+)["']""", m.group(0))
        alt = re.search(r"""alt\s*=\s*["']([^"']*)["']""", m.group(0))
        if src:
            found.append((m.start(), src.group(1), alt.group(1) if alt else ""))
    seen = {url for _, url, _ in found}
    for m in re.finditer(r"""https?://[^\s)"'<>\]]+""", text):
        if m.group(0) not in seen:
            seen.add(m.group(0))
            found.append((m.start(), m.group(0), ""))
    found.sort()
    out, dedup = [], set()
    for _, url, hint in found:
        if url not in dedup:
            dedup.add(url)
            out.append((url, hint))
    return out


def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return name[:150]


def download(url: str, token: str | None) -> tuple[bytes, str]:
    # Public attachments first; retry with the token for private repositories.
    try:
        return http_get(url)
    except urllib.error.URLError as exc:
        if not token:
            raise RuntimeError(str(exc)) from exc
    try:
        return http_get(url, token)
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc)) from exc


def file_name(url: str, hint: str, ctype: str, default_stem: str) -> str:
    """Pick a file name: the URL's last segment, else the link text, else a default."""
    last = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
    for cand in (last, hint):
        if cand and re.search(r"\.[A-Za-z0-9]{1,8}$", cand):
            return safe_name(cand) or default_stem
    ext = IMAGE_TYPES.get(ctype) or mimetypes.guess_extension(ctype) or ""
    stem = safe_name(hint) if hint and hint.lower() not in ("image", "file") else ""
    return (stem or default_stem) + ext


def clean_parts(name: str) -> list[str] | None:
    """Split an archive member path; None if it is unsafe or junk."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or name.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", parts[0]):
        return None
    if parts[0] == "__MACOSX" or parts[-1] in SKIP_NAMES:
        return None
    return parts


class UploadWriter:
    """Writes uploaded files into the figure folder without clobbering generated ones."""

    def __init__(self, fig_dir: Path, reserved: set[str], warnings: list[str]):
        self.fig_dir = fig_dir
        self.reserved = reserved
        self.warnings = warnings
        self.total = 0
        self.written: dict[str, list[str]] = {}

    def _unique(self, rel: str) -> str:
        stem, dot, ext = rel.rpartition(".") if "." in rel.rsplit("/", 1)[-1] else (rel, "", "")
        cand, n = rel, 1
        while cand in self.reserved or (self.fig_dir / cand).exists():
            cand = f"{stem}_{n}{dot}{ext}"
            n += 1
        return cand

    def _fits(self, field: str, display: str, size: int) -> bool:
        if size > MAX_FILE_BYTES:
            self.warnings.append(f"**{FIELDS[field]}**: skipped `{display}` ({size // 2**20} MB): "
                                 "GitHub doesn't accept files over 100 MB. Link to it from **Input data sources** instead.")
            return False
        if self.total + size > MAX_TOTAL_BYTES:
            self.warnings.append(f"**{FIELDS[field]}**: skipped `{display}`: uploads exceed the 1 GB total limit.")
            return False
        return True

    def add(self, field: str, dest: str, parts: list[str], data: bytes) -> None:
        display = "/".join(parts)
        if not self._fits(field, display, len(data)):
            return
        if len(data) > WARN_FILE_BYTES:
            self.warnings.append(f"**{FIELDS[field]}**: `{display}` is {len(data) // 2**20} MB; consider Git LFS or external storage.")
        wanted = "/".join([dest] + [safe_name(p) or "_" for p in parts])
        rel = self._unique(wanted)
        if rel != wanted:
            self.warnings.append(f"**{FIELDS[field]}**: `{wanted}` already exists, saved as `{rel}`.")
        path = self.fig_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.total += len(data)
        self.written.setdefault(dest, []).append(rel)

    def add_archive(self, field: str, dest: str, name: str, data: bytes) -> None:
        members: list[tuple[list[str], int, Callable[[], bytes]]] = []
        try:
            if name.lower().endswith(".zip"):
                zf = zipfile.ZipFile(io.BytesIO(data))
                for info in zf.infolist():
                    parts = None if info.is_dir() else clean_parts(info.filename)
                    if parts:
                        members.append((parts, info.file_size, lambda i=info: zf.read(i)))
            else:
                tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
                for m in tf.getmembers():
                    parts = clean_parts(m.name) if m.isfile() else None  # no links/devices
                    if parts:
                        members.append((parts, m.size, lambda m=m: tf.extractfile(m).read()))
        except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
            self.warnings.append(f"**{FIELDS[field]}**: couldn't open archive `{name}` ({exc}).")
            return
        if not members:
            self.warnings.append(f"**{FIELDS[field]}**: archive `{name}` contains no files.")
            return
        # A zipped folder usually wraps everything in one top-level directory: drop it,
        # so `code.zip` containing `code/plot.py` lands at `code/plot.py`, not `code/code/plot.py`.
        tops = {p[0] for p, _, _ in members}
        if len(tops) == 1 and all(len(p) > 1 for p, _, _ in members):
            members = [(p[1:], s, r) for p, s, r in members]
        for parts, size, read in members:
            if not self._fits(field, "/".join(parts), size):
                continue  # checked before reading, so oversized members are never decompressed
            self.add(field, dest, parts, read())

    def add_field(self, field: str, dest: str, text: str, token: str | None, default_stem: str) -> None:
        links = attachment_links(text)
        if text and not links:
            self.warnings.append(f"**{FIELDS[field]}**: no uploaded file or URL found.")
        for url, hint in links:
            try:
                data, ctype = download(url, token)
            except RuntimeError as exc:
                self.warnings.append(f"**{FIELDS[field]}**: couldn't download <{url}> ({exc}); add it to `{dest}/` by hand.")
                continue
            if ctype == "text/html":
                self.warnings.append(f"**{FIELDS[field]}**: <{url}> is a web page, not a file; skipped.")
                continue
            name = file_name(url, hint, ctype, default_stem)
            if name.lower().endswith(ARCHIVE_EXTS):
                self.add_archive(field, dest, name, data)
            else:
                self.add(field, dest, [name], data)


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
def q(s) -> str:
    """Quote a scalar for YAML (a JSON string is a valid YAML double-quoted scalar)."""
    return json.dumps(s, ensure_ascii=False)


def cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def link(label: str, url: str) -> str:
    return f"[{label or url}]({url})" if is_url(url) else (f"{label} (`{url}`)" if url else label)


def badges(v: dict, owner: str) -> str:
    out = []
    if v["doi"]:
        out.append(f"[![DOI](https://zenodo.org/badge/DOI/{v['doi']}.svg)](https://doi.org/{v['doi']})")
    lic = v["license"].replace("-", "--")
    out.append(f"![License: {v['license']}](https://img.shields.io/badge/License-{lic}-blue.svg)")
    out.append(f"![GitHub release](https://img.shields.io/github/v/release/{owner}/{v['repo_name']}?logo=github)")
    return "\n".join(out)


def bullets(items: list[str], empty: str) -> str:
    return "\n".join(f"- {i}" for i in items) if items else empty


def render(name: str, **values) -> str:
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    return Template(text).substitute(values)


def citation_cff(v: dict, owner: str) -> str:
    out = [f"title: {q(v['fig_title'])}",
           f"abstract: {q(v['description'])}",
           "authors:"]
    for a in v["authors"]:
        out.append(f"  - family-names: {q(a['family-names'])}")
        out.append(f"    given-names: {q(a['given-names'])}")
        for k in ("affiliation", "orcid"):
            if k in a:
                out.append(f"    {k}: {q(a[k])}")
    out += ["cff-version: 1.2.0",
            f"version: {q(v['version'])}",
            f"date-released: {date.today().isoformat()}",
            "repository-code: " + q("https://github.com/%s/%s" % (owner, v["repo_name"])),
            "keywords:"]
    out += [f"  - {q(k)}" for k in v["keywords"]]
    if v["doi"]:
        out.append(f"doi: {q(v['doi'])}")
    out += [f"license: {q(v['license'])}",
            'message: "If you use this repository, please cite it using the following metadata."']
    return "\n".join(out) + "\n"


def code_yml(v: dict) -> str:
    out = ["# code.yml: metadata for the contents of the 'code/' directory",
           "",
           'description: "Contains scripts and tools used for data processing, modeling, and analysis."',
           ""]
    out.append("scripts:" if v["scripts"] else "scripts: []")
    for name, path, desc in v["scripts"]:
        out += [f"  - name: {q(name)}", f"    path: {q(path)}", f"    description: {q(desc)}"]
    out += ["", f"language: {q(v['language'])}", ""]
    out.append("related_repositories:" if v["related"] else "related_repositories: []")
    for name, url, relation in v["related"]:
        out += [f"  - name: {q(name)}", f"    url: {q(url)}", f"    relation: {q(relation or 'Resource')}"]
    return "\n".join(out) + "\n"


def input_data_yml(v: dict) -> str:
    out = ["# Input data sources. Uploaded input files, if any, sit next to this file;",
           "# datasets too large for GitHub (100 MB per file) are documented here by link only.",
           "# Each entry follows the schema of data/intermediate_data/intermediate_data.yml.",
           ""]
    out.append("datasets:" if v["datasets"] else "datasets: []")
    for name, lic, download, docs, org, contact in v["datasets"]:
        out += [f"  - dataset:",
                f"      name: {q(name)}",
                f"      license: {q(lic)}",
                f"    access:",
                f"      access_links:",
                f"        download_url: {q(download)}",
                f"        documentation: {q(docs)}",
                f"      other:",
                f"        organization: {q(org)}",
                f"        system: \"\"",
                f"        data_owner_contact: {q(contact)}",
                f"    notes:",
                f"      additional_comments: \"\""]
    return "\n".join(out) + "\n"


def figure_yml(v: dict, image: str | None, files: list[str]) -> str:
    out = ["figure:",
           f"  number: {q(v['fig_number'])}",
           f"  title: {q(v['fig_title'])}",
           f"  chapter: {v['chapter']}",
           f"  file: {q(image or '')}"]
    out.append("  files:" if files else "  files: []")
    out += [f"    - {q(p)}" for p in files]
    out.append("  expected_output_paths:" if v["outputs"] else "  expected_output_paths: []")
    out += [f"    - {q(p)}" for p in v["outputs"]]
    return "\n".join(out) + "\n"


def build(v: dict, owner: str, out: Path, token: str | None, warnings: list[str]) -> None:
    if out.exists():
        shutil.rmtree(out)
    for rel in COPY_VERBATIM:
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dst)

    fig = out / v["folder"]
    for rel in COPY_FIGURE:
        dst = fig / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / FIGURE_EXAMPLE / rel, dst)
    (fig / "code").mkdir(parents=True)
    (fig / "figure").mkdir(parents=True)

    # Uploaded files go in first; GENERATED paths are reserved so an upload named
    # e.g. README.md is saved as README_1.md instead of being overwritten below.
    uploads = UploadWriter(fig, set(GENERATED) | set(COPY_FIGURE), warnings)
    for field, dest in UPLOADS:
        uploads.add_field(field, dest, v[field], token, default_stem=v["folder"])
    figure_files = uploads.written.get("figure", [])
    image_rel = next((p for p in sorted(figure_files, key=lambda p: (p.count("/"), figure_files.index(p)))
                      if Path(p).suffix.lower() in IMAGE_EXTS), None)
    if v["figure_files"] and not image_rel:
        warnings.append("**Figure files**: no image found for the README preview; add one to `figure/` by hand.")

    (fig / "LICENSE").write_text(license_text(v["license"], v["holder"], token), encoding="utf-8")
    (fig / "CITATION.cff").write_text(citation_cff(v, owner), encoding="utf-8")
    (fig / "code" / "code.yml").write_text(code_yml(v), encoding="utf-8")
    (fig / "data" / "input_data" / "input_data.yml").write_text(input_data_yml(v), encoding="utf-8")
    (fig / "figure" / "figure.yml").write_text(figure_yml(v, image_rel, figure_files), encoding="utf-8")

    def file_list(dest: str) -> str:
        return bullets([f"[`{p}`](./{urllib.parse.quote(p)})" for p in uploads.written.get(dest, [])], "")

    code_files = file_list("code")
    data_files = "\n\n".join(
        f"Files in `{dest}/`:\n\n{lst}"
        for dest in ("data/input_data", "data/intermediate_data", "data/final_data")
        if (lst := file_list(dest)))

    scripts = bullets([f"{link(n, p)}: {d}" if d else link(n, p) for n, p, d in v["scripts"]],
                      "_No scripts listed yet. Document them in [`code/code.yml`](./code/code.yml)._")
    related = bullets([f"{link(n, u)} ({r or 'Resource'})" for n, u, r in v["related"]], "")
    datasets = bullets(
        [" · ".join(x for x in (
            f"**{link(name, download)}**",
            f"license: {lic}" if lic else "",
            link("documentation", docs) if docs else "",
            org) if x)
         for name, lic, download, docs, org, _ in v["datasets"]],
        "_No input data sources listed yet. Document them in [`data/input_data/input_data.yml`](./data/input_data/input_data.yml)._")
    links = bullets([link(lbl, url) for lbl, url in v["links"]], "_No additional links._")
    preview = (f"![Figure {v['fig_number']}](./{image_rel})" if image_rel
               else "_Add the figure image to `figure/` and reference it here._")

    (fig / "README.md").write_text(render(
        "figure_README.md",
        fig_title=v["fig_title"], badges=badges(v, owner), fig_number=v["fig_number"],
        chapter=v["chapter"], preview=preview, description=v["description"],
        install=v["install"] or "_Describe how to set up the environment and run the code._",
        outputs=bullets([f"`{p}`" for p in v["outputs"]], "_Not provided yet._"),
        language=v["language"], scripts=scripts,
        related=f"\nRelated repositories:\n\n{related}\n" if related else "",
        code_files=f"\nFiles in `code/`:\n\n{code_files}\n" if code_files else "",
        datasets=datasets, data_files=f"\n{data_files}\n" if data_files else "",
        links=links, license=v["license"],
    ), encoding="utf-8")

    thumb = f"![{v['folder']}](./{v['folder']}/{image_rel})" if image_rel else ""
    row = f"| [{v['folder']}](./{v['folder']}/) | {thumb} | {cell(v['fig_title'])} |"
    (out / "README.md").write_text(render(
        "README.md", chapter=v["chapter"], chapter_title=v["chapter_title"],
        badges=badges(v, owner), figure_rows=row,
    ), encoding="utf-8")


# ----------------------------------------------------------------------------
def set_outputs(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for k, val in kv.items():
            fh.write(f"{k}={str(val).replace(chr(10), ' ')}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--event", required=True, help="path to the GitHub event JSON")
    ap.add_argument("--out", required=True, type=Path, help="directory to render the new repo into")
    ap.add_argument("--meta", required=True, type=Path, help="directory for error.md / warnings.md")
    args = ap.parse_args()

    args.meta.mkdir(parents=True, exist_ok=True)
    owner = os.environ.get("TARGET_OWNER", "").strip()
    token = os.environ.get("GH_TOKEN") or None

    event = json.loads(Path(args.event).read_text(encoding="utf-8"))
    body = (event.get("issue") or {}).get("body") or ""
    try:
        if not owner:
            raise FormError("- The `TARGET_OWNER` repository variable (or repository owner) is not set.")
        values = validate(parse_form(body))
    except FormError as exc:
        (args.meta / "error.md").write_text(
            "The request couldn't be processed:\n\n" + str(exc) + "\n", encoding="utf-8")
        print(exc, file=sys.stderr)
        return 1

    warnings: list[str] = []
    try:
        build(values, owner, args.out, token, warnings)
    except RuntimeError as exc:
        (args.meta / "error.md").write_text(f"- {exc}\n", encoding="utf-8")
        print(exc, file=sys.stderr)
        return 1

    if warnings:
        (args.meta / "warnings.md").write_text("\n".join(f"- {w}" for w in warnings) + "\n", encoding="utf-8")
    description = f"IPCC AR7 WG1 Chapter {values['chapter']}: {values['chapter_title']}"[:350]
    set_outputs(owner=owner, name=values["repo_name"], visibility=values["visibility"],
                description=description, folder=values["folder"])
    print(f"Rendered {owner}/{values['repo_name']} into {args.out}")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
