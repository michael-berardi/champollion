"""The Champollion command-line interface and named operational failures."""
from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from .findings import ChampollionError
from .sources import add_source, mkdir_private, read_json, write_json


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ChampollionError(message, cause="usage")


def _json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print only the JSON result")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="champollion", description="Offline mechanical translation-protocol checks")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("directory", nargs="?", default=".")
    _json_flag(init)
    source = commands.add_parser("source").add_subparsers(dest="source_command", required=True)
    add = source.add_parser("add")
    add.add_argument("--id", required=True)
    origin = add.add_mutually_exclusive_group(required=True)
    origin.add_argument("--file")
    origin.add_argument("--url")
    for flag in ("provider", "edition", "revision", "rights"):
        add.add_argument("--" + flag, required=True)
    add.add_argument("--note", default="")
    add.add_argument("--root", default=".")
    add.add_argument("--replace", action="store_true")
    _json_flag(add)
    compare = source.add_parser("compare", help="list the words an Original and a second witness of its printing do not share")
    compare.add_argument("original", help="a work document (its Original section) or a plain text")
    compare.add_argument("witness", help="plain text of the same printing: another transcription or OCR of its pages")
    compare.add_argument("--start", help="first words of the compared stretch in the witness")
    compare.add_argument("--end", help="last words of the compared stretch in the witness")
    compare.add_argument("--ocr", action="store_true", help="drop variants whose witness words occur nowhere else")
    compare.add_argument("--fold", action="append", default=[], metavar="OLD=NEW", help="treat two spellings as one; repeatable")
    compare.add_argument("--max-per-1000", type=float, help="optional: fail above this many changed words per 1000")
    _json_flag(compare)
    for name in ("check", "lint"):
        check = commands.add_parser(name)
        check.add_argument("paths", nargs="*")
        check.add_argument("--root", default=".")
        check.add_argument("--profile")
        check.add_argument("--baseline")
        check.add_argument("--strict", action="store_true")
        check.add_argument("--quiet", action="store_true")
        _json_flag(check)
    packets = commands.add_parser("packets")
    packets.add_argument("--register")
    packets.add_argument("--units")
    packets.add_argument("--root", default=".")
    packets.add_argument("--out")
    _json_flag(packets)
    tools = packets.add_subparsers(dest="packets_command", required=False)
    split = tools.add_parser("split", help="split a text into packets of at most N words or chars at block boundaries")
    split.add_argument("source")
    split_limit = split.add_mutually_exclusive_group(required=True)
    split_limit.add_argument("--max-words", type=int)
    split_limit.add_argument("--max-chars", type=int)
    split.add_argument("--out", dest="packet_out", required=True)
    _json_flag(split)
    for name in ("verify", "join"):
        tool = tools.add_parser(name)
        if name == "verify":
            tool.add_argument("source_dir")
            tool.add_argument("draft_dir")
        else:
            tool.add_argument("draft_dir")
            tool.add_argument("--out", dest="packet_out", required=True)
            tool.add_argument("--source", dest="source_dir", help="verify against these source packets first")
        tool.add_argument("--anchor", help="paragraph-anchor regex (multiline); default [ID nnnn] at line start")
        tool.add_argument("--page", help="page-marker regex; default [YYYY page]")
        _json_flag(tool)
    screen = tools.add_parser("screen", help="early REG-3 screen: compare two registers' draft packets while translating")
    screen.add_argument("reference_dir")
    screen.add_argument("compared_dir")
    screen.add_argument("--run", type=int, default=8, help="shared-run length in tokens (default 8)")
    screen.add_argument("--max-near-copy", type=float, default=0.10, help="allowed share of near-copy paragraphs")
    screen.add_argument("--min-contrast", type=float, default=None, help="optional: fail when mean sentence lengths differ by less than this fraction")
    screen.add_argument("--rewrite-orders", dest="rewrite_out", help="write one rewrite work order per over-limit packet here")
    screen.add_argument("--source-dir", dest="screen_source", help="source packets named in rewrite orders")
    _json_flag(screen)
    assemble = commands.add_parser("assemble")
    assemble.add_argument("--register", required=True)
    assemble.add_argument("--from", dest="directory", required=True)
    assemble.add_argument("--work")
    _json_flag(assemble)
    report = commands.add_parser("report")
    report.add_argument("--root", default=".")
    report.add_argument("--profile")
    _json_flag(report)
    _json_flag(commands.add_parser("rules"))
    validate = commands.add_parser("profile").add_subparsers(dest="profile_command", required=True).add_parser("validate")
    validate.add_argument("file")
    _json_flag(validate)
    export = commands.add_parser("export", help="typeset a work as PDF and EPUB (Kindle) books")
    export.add_argument("work", help="path of a work .md file")
    export.add_argument("--edition", action="append", help="original, musean, plain, historical (repeatable; default: every edition present)")
    export.add_argument("--format", action="append", choices=("pdf", "epub"), help="repeatable; default: both")
    export.add_argument("--out", required=True, help="output directory")
    export.add_argument("--publisher", default="Champollion")
    export.add_argument("--site-url", default="")
    export.add_argument("--motif", default="§", help="cover emblem")
    export.add_argument("--deep", default="#2b2118", help="cover colour")
    export.add_argument("--accent", default="#b8924a", help="accent colour")
    export.add_argument("--unit-noun", default="Part", help="what the work calls its divisions (Book, Chapter, ...)")
    export.add_argument("--font-css", help="@font-face stylesheet (absolute file: URLs) for PDF and cover rendering")
    export.add_argument("--epub-font", action="append", default=[], metavar="FAMILY=FILE", help="embed a font in Egyptian originals (repeatable)")
    export.add_argument("--assets-dir", default="", help="directory that resolves /figures/... image paths")
    export.add_argument("--colophon", default="")
    export.add_argument("--translator-credit", action="append", default=[], metavar="NAME=CREDIT",
                        help="print CREDIT where the front matter names translator NAME (repeatable)")
    export.add_argument("--mdc", action="store_true", help="set Egyptian originals written in Manuel de Codage in standard transliteration")
    export.add_argument("--inline-emphasis", action="store_true", help="render paired *italics* and **bold** in edition text; off by default")
    export.add_argument("--chrome", help="Chrome/Chromium binary (or $CHAMPOLLION_CHROME)")
    _json_flag(export)
    summary = commands.add_parser("summary").add_subparsers(dest="summary_command", required=True)
    units = summary.add_parser("units")
    units.add_argument("work")
    units.add_argument("--register", default="plain")
    units.add_argument("--profile")
    _json_flag(units)
    sc = summary.add_parser("check")
    sc.add_argument("paths", nargs="*")
    sc.add_argument("--root", default=".")
    sc.add_argument("--profile")
    sc.add_argument("--dir", default="summaries")
    sc.add_argument("--works-glob")
    sc.add_argument("--require", action="store_true")
    sc.add_argument("--lang")
    _json_flag(sc)
    ss = summary.add_parser("schema")
    ss.add_argument("--version", type=int, choices=(1, 2), default=1)
    vendor = commands.add_parser("vendor")
    vendor.add_argument("--into", required=True)
    vendor.add_argument("--tag")
    _json_flag(vendor)
    verify = commands.add_parser("verify-vendor")
    verify.add_argument("directory", nargs="?", default=".")
    _json_flag(verify)
    update = commands.add_parser("update", help="check for and install a newer stable release")
    action = update.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="report only: exit 0 current, 10 available, 1 failed")
    action.add_argument("--skip", action="store_true", help="hide the notice for this version")
    action.add_argument("--auto", choices=("on", "off", "status"), help="install future updates automatically")
    action.add_argument("--rollback", action="store_true", help="restore the version kept by the last update")
    action.add_argument("--auto-install", action="store_true", help=argparse.SUPPRESS)
    _json_flag(update)
    review = commands.add_parser("review", help="source-language review: packets, second reading, guarded apply, record")
    review_sub = review.add_subparsers(dest="review_command", required=True)
    rp = review_sub.add_parser("packets", help="write one deterministic reviewer packet per passage")
    rp.add_argument("--work", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--root", default=".")
    rp.add_argument("--profile")
    rp.add_argument("--piece-chars", type=int, default=5000)
    _json_flag(rp)
    rv = review_sub.add_parser("verify-packets", help="validate reviewer replies and write second-reader packets")
    rv.add_argument("--work", required=True)
    rv.add_argument("--replies", required=True)
    rv.add_argument("--out", required=True)
    rv.add_argument("--root", default=".")
    rv.add_argument("--profile")
    rv.add_argument("--index", help="packets index.json (default: <replies>/index.json)")
    _json_flag(rv)
    ra = review_sub.add_parser("apply", help="apply only findings the second reader confirmed or amended")
    ra.add_argument("--work", required=True)
    ra.add_argument("--replies", required=True)
    ra.add_argument("--root", default=".")
    ra.add_argument("--profile")
    ra.add_argument("--index", help="verify index.json (default: <replies>/index.json)")
    ra.add_argument("--dry-run", action="store_true")
    _json_flag(ra)
    rs = review_sub.add_parser("status", help="report review coverage and pending replies")
    rs.add_argument("--work", required=True)
    rs.add_argument("--replies", required=True)
    rs.add_argument("--root", default=".")
    rs.add_argument("--profile")
    rs.add_argument("--index", help="packets or verify index.json (default: <replies>/index.json)")
    _json_flag(rs)
    rr = review_sub.add_parser("record", help="write a VER-11-shaped review record without changing the work")
    rr.add_argument("--work", required=True)
    rr.add_argument("--replies", required=True)
    rr.add_argument("--reviewer", required=True)
    rr.add_argument("--out", required=True)
    rr.add_argument("--root", default=".")
    rr.add_argument("--profile")
    rr.add_argument("--index", help="verify index.json (default: <replies>/index.json)")
    rr.add_argument("--require-complete", action="store_true",
                    help="refuse to write a record unless every non-empty passage is reviewed")
    _json_flag(rr)
    return parser


def _profile(root: Path, explicit: Optional[str] = None) -> Any:
    from .profile import load_profile
    if explicit:
        path = Path(explicit)
    else:
        config_path = root / "champollion.json"
        config = read_json(config_path)
        if not isinstance(config, dict):
            raise ChampollionError(f"{config_path}: expected configuration object", cause="configuration")
        selected = config.get("profile_path", config.get("profile"))
        if not isinstance(selected, str) or not selected or selected == "champollion-profile/1":
            raise ChampollionError(f"{config_path}: missing profile_path", cause="configuration")
        path = Path(selected)
    return load_profile(path if path.is_absolute() else root / path)


def _baseline(profile: Any, filename: str, root: Path) -> Any:
    from .profile import profile_json, validate_profile
    path = Path(filename)
    path = path if path.is_absolute() else root / path
    obj = read_json(path)
    if isinstance(obj, list):
        exceptions = obj
    elif isinstance(obj, dict) and set(obj) == {"exceptions"}:
        exceptions = obj["exceptions"]
    else:
        raise ChampollionError(f"{path}: baseline requires dated exception records with owner and expiry; legacy baselines are not VER-12 records", cause="schema")
    settings = profile_json(profile)
    settings["exceptions"] = list(settings["exceptions"]) + exceptions if isinstance(exceptions, list) else exceptions
    validated = validate_profile(settings, str(path))
    digest = hashlib.sha256(json.dumps(settings, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()
    return replace(validated, path=profile.path, fingerprint="sha256:" + digest)


def _works(root: Path, selected: Sequence[str] = ()) -> list:
    paths = []
    try:
        if selected:
            for item in selected:
                path = Path(item)
                path = path if path.is_absolute() else root / path
                if path.is_dir():
                    paths.extend(sorted(path.glob("*.md")))
                elif path.is_file():
                    paths.append(path)
                else:
                    raise ChampollionError(f"{path}: work path does not exist", cause="IO")
        else:
            directory = root / "works"
            if not directory.is_dir():
                raise ChampollionError(f"{directory}: works directory missing", cause="configuration")
            paths = sorted(directory.glob("*.md"))
    except OSError as exc:
        raise ChampollionError(f"{root}: {exc}", cause="IO") from exc
    if not paths:
        raise ChampollionError(f"{root}: no work documents selected", cause="configuration")
    identities = [str(p.resolve()) for p in paths]
    if len(identities) != len(set(identities)):
        raise ChampollionError("duplicate work path selected", cause="usage")
    return paths


def _one_work(root: Path, selected: Optional[str] = None) -> Any:
    from .format import parse_work
    paths = _works(root, [selected] if selected else [])
    if len(paths) != 1:
        raise ChampollionError("select one work: assemble requires --work when the root has more than one work; packets requires a single-work root", cause="usage")
    return parse_work(paths[0])


def _init(directory: str) -> dict:
    from .vendor import profile_directory
    root = Path(directory).resolve()
    paths = (root / "champollion.json", root / "sources" / "manifest.json")
    if any(path.exists() for path in paths):
        raise ChampollionError(f"{root}: scaffold already exists", cause="configuration")
    profile = profile_directory() / "generic.json"
    if not profile.is_file():
        raise ChampollionError(f"{profile}: generic profile missing", cause="configuration")
    try:
        mkdir_private(root / "works")
    except OSError as exc:
        raise ChampollionError(f"{root}: {exc}", cause="IO") from exc
    local_profile = root / "profiles" / "generic.json"
    if local_profile.exists():
        raise ChampollionError(f"{local_profile}: refusing to overwrite existing profile", cause="configuration")
    write_json(local_profile, read_json(profile))
    write_json(paths[0], {"profile": "champollion-profile/1", "name": root.name, "profile_path": "profiles/generic.json"})
    write_json(paths[1], {"records": []})
    return {"root": str(root), "created": ["champollion.json", "profiles/generic.json", "sources/manifest.json", "works/"]}


def _emit(obj: dict, json_mode: bool, text: str) -> None:
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) if json_mode else text)


def _check(args: argparse.Namespace) -> int:
    from .report import build_report, render_text
    root = Path(args.root).resolve()
    profile = _profile(root, args.profile)
    if getattr(args, "baseline", None):
        profile = _baseline(profile, args.baseline, root)
    report = build_report(_works(root, getattr(args, "paths", ())), profile, str(root),
                          datetime.now(timezone.utc).date().isoformat())
    output = render_text(report, json_mode=args.json)
    if getattr(args, "quiet", False) and not args.json:
        output = "\n".join(output.splitlines()[:-1])
    if output:
        print(output)
    counts = report["counts"]
    return int(bool(counts["errors"] or (getattr(args, "strict", False) and counts["warnings"])))


def _summary(args: argparse.Namespace) -> int:
    from .summary import summary_prompt_spec, section_units, basis_hash, validate, _section, load_work as parse_work
    from .findings import Finding, findings_json, format_finding
    if args.summary_command == "schema":
        print(json.dumps(summary_prompt_spec(getattr(args, "version", 1)), ensure_ascii=False, indent=2))
        return 0
    if args.summary_command == "units":
        work = parse_work(args.work)
        if args.profile or (Path.cwd() / "champollion.json").is_file():
            profile = _profile(Path.cwd(), args.profile)
        else:
            from .profile import load_profile
            from .vendor import profile_directory
            profile = load_profile(profile_directory() / "mouseia.json")
        units = section_units(work, args.register, profile)
        digest = basis_hash(_section(work, args.register, profile))
        result = {"work": work.front.get("slug") or Path(work.path).stem, "register": args.register,
                  "sha256": digest, "units": [{"n": n, "label": label, "chars": len(text), "sha256": basis_hash(text)} for n,label,text in units]}
        _emit(result, args.json, "\n".join([f"sha256: {digest}"] + [f"{n} {label} ({len(text)} chars) sha256: {basis_hash(text)}" for n,label,text in units]))
        return 0
    root = Path(args.root).resolve()
    profile = _profile(root, args.profile)
    def _is_work(p: Path) -> bool:
        try:
            with open(p, encoding="utf-8") as fh:
                return fh.readline().rstrip("\r\n") == "---"
        except (OSError, UnicodeError):
            return False
    # A glob selects work documents only: registers and notes without front matter are not works.
    paths = sorted(p for p in root.glob(args.works_glob) if _is_work(p)) if args.works_glob and not args.paths else _works(root, args.paths)
    if not paths:
        raise ChampollionError("no work documents selected", cause="configuration")
    works = [parse_work(p) for p in paths]
    # Related works may name any work of the corpus, not only the works selected for this check.
    from .format import parse_front_matter
    corpus_paths = set(paths)
    if args.works_glob:
        corpus_paths.update(p for p in root.glob(args.works_glob) if _is_work(p))
    else:
        for p in paths:
            corpus_paths.update(q for q in Path(p).parent.glob("*.md") if _is_work(q))
    ids = {w.front.get("slug") or Path(w.path).stem for w in works}
    for p in corpus_paths:
        try:
            front, _ = parse_front_matter(Path(p).read_text(encoding="utf-8"), str(p))
        except (ChampollionError, OSError, UnicodeError):
            continue
        ids.add(front.get("slug") or Path(p).stem)
    findings = []
    for work in works:
        wid = work.front.get("slug") or Path(work.path).stem
        if Path(wid).name != wid or wid in (".", ".."):
            raise ChampollionError(f"invalid work id {wid!r}", cause="schema")
        path = root / args.dir / (wid + ".json")
        if not path.exists():
            if args.require: findings.append(Finding("SUM-MISSING", "SUM-MISSING", "error", f"{path}: summary missing", work=wid))
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError) as exc:
            findings.append(Finding("SUM-SCHEMA", "SUM-SCHEMA", "error", f"{path}: invalid JSON: {exc}", work=wid))
            continue
        findings.extend(validate(obj, work, profile, ids, lang=args.lang))
    result = {"findings": findings_json(findings), "counts": {"errors": sum(f.severity == "error" for f in findings), "warnings": sum(f.severity == "warn" for f in findings)}}
    _emit(result, args.json, "\n".join(format_finding(f) for f in findings) or "summary checks passed")
    return int(bool(result["counts"]["errors"]))


def _review(args: argparse.Namespace) -> int:
    from .review import ReviewWork, apply_findings, review_record, review_status, verify_packets, write_review_packets
    root = Path(args.root).resolve()
    profile = _profile(root, args.profile)
    work_path = Path(args.work)
    work = ReviewWork(work_path if work_path.is_absolute() else root / work_path, profile, str(root))
    if args.review_command == "packets":
        result = write_review_packets(work, args.out, args.piece_chars)
        _emit(result, args.json, "\n".join(str(Path(result["out"]) / p["file"]) for p in result["pieces"]))
        return 0
    if args.review_command == "verify-packets":
        result = verify_packets(work, args.replies, args.out, args.index)
        _emit(result, args.json, f"{result['packets']} second-reader packets, {result['proposals']} proposals, "
                                 f"{len(result['invalid_replies'])} invalid replies")
        return int(bool(result["invalid_replies"]))
    if args.review_command == "apply":
        result = apply_findings(work, args.replies, args.index, write=not args.dry_run)
        lines = ([f"applied {m['id']} [{m['edition']}]: {m['quote'][:60]!r}" for m in result["applied"]]
                 + [f"refused {m['id']} [{m['edition']}]: {m['refusal']}" for m in result["refused"]]
                 + [f"rejected {m['id']} [{m['edition']}] by second reader" for m in result["rejected"]]
                 + [f"source finding {m['id']}: left for the editor" for m in result["source_findings"]])
        _emit(result, args.json, "\n".join(lines) if lines else "nothing to apply")
        return int(bool(result["refused"] or result["invalid_replies"]))
    if args.review_command == "status":
        result = review_status(work, args.replies, args.index)
        summary = (f"{result['work']} ({result['stage']}): {result['pieces_reviewed']}/{result['pieces_total']} "
                   f"passages reviewed ({'complete' if result['complete'] else 'incomplete'})")
        _emit(result, args.json, summary)
        return int(not result["complete"])
    try:
        result = review_record(work, args.replies, args.reviewer, args.out, args.index,
                               require_complete=args.require_complete)
    except ChampollionError as exc:
        if args.require_complete and exc.cause == "VER-10":
            if args.json:
                _emit({"work": work.work.slug, "complete": False, "error": str(exc)}, True, "")
            else:
                print(f"champollion: VER-10: {exc}", file=sys.stderr)
            return 1
        raise
    record = {key: value for key, value in result.items() if key != "record"}
    _emit(record, args.json,
          f"recorded {result['coverage']} review of {result['work']} "
          f"({result['pieces_reviewed']}/{result['pieces_total']} passages) to {result['out']}")
    return 0


def _update(args: argparse.Namespace) -> int:
    from . import __version__, updates
    if args.auto_install:
        return updates.auto_install()
    if args.auto:
        if args.auto != "status":
            updates.save_state(auto=args.auto == "on", asked_auto=True)
        status = updates.auto_status()
        lines = [f"check for updates automatically: {'on' if status['check_automatically'] else 'off'}",
                 f"install updates automatically: {'on' if status['install_automatically'] else 'off'}",
                 f"version {__version__}"]
        if status["last_auto_error"]:
            lines.append(f"last automatic install failed: {status['last_auto_error']}")
        _emit(status, args.json, "\n".join(lines))
        return 0
    if args.rollback:
        _emit(updates.rollback_install(), args.json, "restored the previous version; it applies next run")
        return 0
    if args.skip:
        version = updates.skip_current()
        _emit({"skipped": version}, args.json, f"skipped {version}; a newer release will notify again"
              if version else f"champollion {__version__} is current")
        return 0
    result = updates.check_now()
    status, latest = result["status"], result["latest"]
    if args.check:
        if args.json:
            _emit({"status": status, "latest": latest, "cause": result["cause"], "current": __version__}, True, "")
        elif status == "failed":
            print(f"champollion: update check failed: {result['cause']}", file=sys.stderr)
        elif status == "available":
            print(f"champollion {latest} available (you have {__version__})")
        else:
            print(f"champollion {__version__} is current")
        return {"current": 0, "available": 10}.get(status, 1)
    if status == "failed":
        raise ChampollionError(f"update check failed: {result['cause']}", cause="update")
    if status != "available":
        _emit({"current": __version__, "status": status}, args.json, f"champollion {__version__} is current")
        return 0
    kind, notes = updates.detect_install_kind(), updates.release_notes(result["notes"])
    interactive = not args.json and sys.stdin.isatty() and sys.stderr.isatty()
    if not args.json:
        print(f"champollion {latest} available (you have {__version__})")
        if notes:
            print(notes)
        if kind in updates.MANAGERS:
            print("runs: " + shlex.join(updates.manager_command(kind, result["tag"])))
    updates.refuse_install(kind)
    if interactive and updates.ask(f"Install {latest} now? [Y/n] ") not in ("", "y", "yes"):
        return 0
    installed = updates.install(kind, latest, result["tag"])
    if args.json:
        _emit({"current": __version__, "new": latest, "notes": notes, "install_kind": kind,
               "installed": installed}, True, "")
        return 0
    print(f"installed champollion {latest}; it applies next run")
    state = updates.load_state()
    if interactive and not state.get("auto") and not state.get("asked_auto") and updates.can_self_update(kind):
        answer = updates.ask("Install future updates automatically? [y/N] ")
        updates.save_state(auto=answer in ("y", "yes"), asked_auto=True)
    return 0


def _dispatch(args: argparse.Namespace) -> int:
    command = args.command
    if command == "update":
        return _update(args)
    if command == "summary":
        return _summary(args)
    if command == "review":
        return _review(args)
    if command in ("check", "lint", "report"):
        return _check(args)
    if command == "init":
        result = _init(args.directory)
        _emit(result, args.json, f"initialized {result['root']}")
    elif command == "source" and args.source_command == "compare":
        from . import witness
        result = witness.compare(args.original, args.witness, start=args.start, end=args.end, ocr=args.ocr,
                                 folds=args.fold, max_per_1000=args.max_per_1000)
        _emit(result, args.json, witness.render(result))
        return int(not result["valid"])
    elif command == "source":
        root = Path(args.root).resolve()
        profile = _profile(root) if args.url is None else None
        result = add_source(str(root), profile, id=args.id, file=args.file, url=args.url,
                            provider=args.provider, edition=args.edition, revision=args.revision,
                            rights=args.rights, note=args.note, replace=args.replace)
        _emit(result, args.json, f"stored source {result['id']} sha256:{result['sha256']}")
    elif command == "profile":
        from .profile import load_profile, profile_json
        profile = load_profile(args.file)
        _emit(profile_json(profile), args.json, f"valid profile {profile.name} {profile.fingerprint}")
    elif command == "rules":
        from .rules import rule_catalogue
        rules = rule_catalogue()
        _emit({"rules": rules}, args.json, "\n".join(f"{r['id']} {r['title']}" for r in rules))
    elif command == "packets" and args.packets_command:
        from . import chunking
        patterns = {} if args.packets_command in ("split", "screen") else {
            key: value for key, value in (("anchor", args.anchor), ("page", args.page)) if value is not None}
        if args.packets_command == "split":
            result = chunking.write_split(args.source, args.packet_out,
                                          max_words=args.max_words, max_chars=args.max_chars)
            oversize = [p["file"] for p in result["packets"] if p["oversize"]]
            _emit(result, args.json, f"wrote {len(result['packets'])} packets to {result['out']}" +
                  (f"; oversize single blocks: {', '.join(oversize)}" if oversize else ""))
        elif args.packets_command == "screen":
            from . import independence
            result = independence.screen(args.reference_dir, args.compared_dir, args.run, args.max_near_copy, args.min_contrast)
            if args.rewrite_out:
                result["rewrite_orders"] = independence.write_rewrite_orders(
                    result, args.screen_source or args.reference_dir, args.compared_dir, args.rewrite_out)
            _emit(result, args.json, independence.render(result))
            return int(not result["valid"])
        elif args.packets_command == "verify":
            result = chunking.verify_packets(args.source_dir, args.draft_dir, **patterns)
            _emit(result, args.json, chunking.render_verify(result))
            return int(not result["valid"])
        else:
            result = chunking.join_packets(args.draft_dir, args.packet_out, args.source_dir, **patterns)
            _emit(result, args.json, f"joined {result['packets']} packets into {result['out']}")
    elif command == "packets":
        from .packets import packet_documents, write_packets
        if args.register is None or args.units is None:
            raise ChampollionError("packets requires --register and --units, or one of split, verify, join", cause="usage")
        root = Path(args.root).resolve()
        work = _one_work(root)
        profile = _profile(root)
        if args.out is not None:
            result = write_packets(work, profile, args.register, args.units, str(root), args.out)
            _emit(result, args.json, "\n".join(item["path"] for item in result["files"]))
        else:
            documents = packet_documents(work, profile, args.register, args.units, str(root))
            result = {"work": work.slug, "register": args.register, "packets": documents}
            _emit(result, args.json, "\n".join(item["text"] for item in documents))
    elif command == "assemble":
        from .assemble import assemble_work
        root = Path.cwd()
        result = assemble_work(_one_work(root, args.work), _profile(root), args.register, args.directory, str(root))
        _emit(result, args.json, f"assembled {result['output']}")
    elif command == "export":
        from .export.build import export_book
        from .export.model import available_editions
        from .export.typeset import Options, Theme
        opts = Options(publisher=args.publisher, site_url=args.site_url, unit_noun=args.unit_noun, font_css=args.font_css or "",
                       assets_dir=args.assets_dir, colophon=args.colophon, theme=Theme(deep=args.deep, accent=args.accent, motif=args.motif),
                       translator_names=dict(x.split("=", 1) for x in args.translator_credit if "=" in x),
                       mdc_transliteration=args.mdc, inline_emphasis=args.inline_emphasis)
        editions = args.edition or available_editions(args.work)
        formats = args.format or ["epub", "pdf"]
        files = []
        for edition in editions:
            files.extend(export_book(args.work, edition, formats, args.out, opts, args.chrome, args.epub_font))
        _emit({"work": args.work, "files": files}, args.json,
              "\n".join(f"{f['path']} ({f['bytes']} bytes)" for f in files))
    elif command == "vendor":
        from .vendor import vendor
        result = vendor(args.into, args.tag)
        _emit(result, args.json, f"vendored {result['directory']}")
    elif command == "verify-vendor":
        from .vendor import verify_vendor
        result = verify_vendor(args.directory)
        lines = [f"{kind}: {name}" for kind in ("missing", "extra", "mismatches", "symlinks") for name in result[kind]]
        if result["bytecode"]:
            lines.append(f"ignored {len(result['bytecode'])} __pycache__ bytecode file(s); not integrity evidence")
        _emit(result, args.json, "\n".join(lines) if not result["valid"] else
              "\n".join([f"verified {result['directory']}"] + lines))
        return int(not result["valid"])
    else:
        raise ChampollionError(f"unknown command {command}", cause="usage")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run a documented command, returning 0/1/2/10 and naming operational errors."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    status = 2
    try:
        try:
            args = _parser().parse_args(arguments)
        except SystemExit as exc:
            return int(exc.code)
        from . import updates
        pending = updates.start_check(arguments)
        status = _dispatch(args)
        updates.after_command(pending, args.command, status)
        return status
    except ChampollionError as exc:
        print(f"champollion: {exc.cause or 'operational-error'}: {exc}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as exc:
        print(f"champollion: IO: {exc}", file=sys.stderr)
        return 2
    except (ValueError, TypeError) as exc:
        print(f"champollion: schema: {exc}", file=sys.stderr)
        return 2
    finally:
        # Local lifetimes run after the command, print nothing and never change
        # its exit status. Only an installer-managed copy prunes install debris.
        try:
            from . import retention
            retention.prune(successful=status == 0)
        except Exception:
            pass
