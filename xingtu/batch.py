"""Batch conversion and batch rename logic for 星图.

This module is pure Python: it never imports Qt and can be used from a worker
thread.  ``plan_rename`` only reads the filesystem, ``batch_convert`` writes
new output files through :mod:`xingtu.imaging`, and ``execute_rename`` /
``undo_last_rename`` perform careful two-phase renames with rollback.
"""

from __future__ import annotations

import json
import os
import re
import string
import uuid
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from . import config, imaging, rendering
from .media import kind_for_suffix

__all__ = [
    "BatchConvertOptions",
    "BatchFailure",
    "BatchConvertResult",
    "batch_convert",
    "RenamePlanEntry",
    "RenamePlan",
    "plan_rename",
    "execute_rename",
    "undo_last_rename",
    "rename_history_path",
    "CONVERT_FORMATS",
    "DEFAULT_OUTPUT_DIR_NAME",
    "DEFAULT_RENAME_TEMPLATE",
    "PLACEHOLDERS",
]

CONVERT_FORMATS = ("jpg", "png", "webp")
DEFAULT_OUTPUT_DIR_NAME = "转换结果"
DEFAULT_RENAME_TEMPLATE = "{name}_{n:03d}"
DEFAULT_CONVERT_QUALITY = 88
DEFAULT_MAX_EDGE = 1920

_FORMAT_EXT = {"jpg": ".jpg", "png": ".png", "webp": ".webp"}
_FORMAT_LABELS = {"jpg": "JPG", "png": "PNG", "webp": "WebP"}

#: Placeholders supported inside a rename template, with a short description.
PLACEHOLDERS = (
    ("{name}", "原文件名（不含扩展名）"),
    ("{n}", "序号，从起始序号开始"),
    ("{n:03d}", "补零序号，例如 001"),
    ("{date}", "日期，如 2026-12-21"),
)

_PLACEHOLDER_NAMES = ("name", "n", "date")
_PLACEHOLDER_HELP = (
    "可用占位符：{name}（原文件名）、{n}（序号）、{n:03d}（补零序号）、{date}（日期）。"
)
_NUMBER_SPEC_RE = re.compile(r"^0?[0-9]*d?$")
_ILLEGAL_NAME_CHARS = '<>:"/\\|?*'
_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


# ---------------------------------------------------------------------------
# Shared small helpers
# ---------------------------------------------------------------------------


def _short_error(exc: BaseException | str) -> str:
    text = str(exc).strip()
    return text or (type(exc).__name__ if isinstance(exc, BaseException) else "未知错误")


def _path_key(path: str | os.PathLike[str]) -> str:
    """Case-insensitive absolute key used for conflict checks (Windows semantics)."""

    raw = os.fspath(Path(path).expanduser())
    return os.path.normpath(os.path.abspath(raw)).casefold()


def _list_existing(directory: Path) -> dict[str, bool]:
    """Map casefolded entry name -> is-directory for *directory*."""

    result: dict[str, bool] = {}
    try:
        for entry in directory.iterdir():
            try:
                result[entry.name.casefold()] = entry.is_dir()
            except OSError:
                result[entry.name.casefold()] = False
    except OSError:
        pass
    return result


# ---------------------------------------------------------------------------
# Batch conversion
# ---------------------------------------------------------------------------


@dataclass
class BatchConvertOptions:
    fmt: str = "jpg"  # jpg | png | webp
    quality: int = 88
    max_long_edge: int | None = None
    output_dir: Path | None = None  # None = 源文件夹下 "转换结果"
    overwrite: bool = False


@dataclass
class BatchFailure:
    source: Path
    message: str


@dataclass
class BatchConvertResult:
    succeeded: list[tuple[Path, Path]] = field(default_factory=list)  # (source, output)
    failed: list[BatchFailure] = field(default_factory=list)
    cancelled: bool = False
    output_dir: Path | None = None


def _normalise_convert_options(options: BatchConvertOptions) -> tuple[str, int, int | None]:
    """Validate conversion options and return ``(fmt, quality, max_long_edge)``."""

    raw_fmt = getattr(options, "fmt", "jpg")
    try:
        fmt = imaging.normalize_format(raw_fmt)
    except ValueError:
        fmt = ""
    if fmt not in CONVERT_FORMATS:
        raise ValueError(f"不支持的输出格式：{raw_fmt!r}（支持 JPG、PNG、WebP）")

    try:
        quality = int(getattr(options, "quality", DEFAULT_CONVERT_QUALITY))
    except (TypeError, ValueError):
        raise ValueError("图片质量必须是 1–100 的整数。") from None
    quality = max(1, min(100, quality))

    edge_raw = getattr(options, "max_long_edge", None)
    if edge_raw is None:
        edge: int | None = None
    else:
        try:
            edge = int(edge_raw)
        except (TypeError, ValueError):
            raise ValueError("最长边必须是大于 0 的整数。") from None
        if edge < 1:
            raise ValueError("最长边必须是大于 0 的整数。")
    return fmt, quality, edge


def _default_output_dir(sources: Sequence[Path]) -> Path:
    """``<source folder>/转换结果`` — based on the first source's folder.

    The batch UI always works inside one folder.  For a mixed list the first
    source decides the default folder, which keeps every result together.
    """

    return Path(sources[0]).expanduser().parent / DEFAULT_OUTPUT_DIR_NAME


def _choose_output_path(
    out_dir: Path,
    stem: str,
    ext: str,
    *,
    reserved: set[str],
    existing: dict[str, bool],
    source_keys: set[str],
    overwrite: bool,
) -> Path:
    """Pick a non-conflicting output path.

    * Existing files are skipped (``_2``, ``_3`` …) unless ``overwrite=True``.
    * Source files and directories are never used as targets.
    * Names already produced in this batch stay unique even with ``overwrite``.
    """

    number = 1
    while True:
        name = f"{stem}{ext}" if number == 1 else f"{stem}_{number}{ext}"
        candidate = out_dir / name
        lowered = name.casefold()
        blocked = lowered in reserved
        if not blocked and _path_key(candidate) in source_keys:
            blocked = True
        if not blocked and lowered in existing:
            if existing[lowered] or not overwrite:
                blocked = True
        if not blocked:
            return candidate
        number += 1


def _convert_error_message(source: Path, exc: BaseException) -> str:
    if isinstance(exc, rendering.MediaRenderError):
        return str(exc).strip() or "无法读取这个文件。"
    if isinstance(exc, FileNotFoundError):
        return f"找不到源文件：{source.name}。它可能已被移动或删除。"
    if isinstance(exc, PermissionError):
        return "没有权限读取源文件或写入输出文件夹。"
    if isinstance(exc, IsADirectoryError):
        return "这不是一个可以转换的文件。"
    text = _short_error(exc)
    return f"转换失败：{text}"


class _UnsupportedSource(Exception):
    pass


def batch_convert(
    sources: Sequence[Path],
    options: BatchConvertOptions,
    progress: Callable[[int, int, Path], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> BatchConvertResult:
    """Convert images / PSD / PDF / AI files into JPG, PNG or WebP.

    * Documents (PDF/AI) use only their first page; PSD files use the
      flattened composite.  Decoding goes through :func:`rendering.load_media`
      and writing through :func:`imaging.export_image`.
    * A single bad file is recorded in ``result.failed`` and never stops the
      others.
    * Existing files are never overwritten unless ``options.overwrite`` is
      true; source files are never overwritten either.  Name clashes get a
      ``_2`` / ``_3`` … suffix.
    * ``progress(index, total, source)`` is called with a 1-based index when a
      file is about to be processed.  ``should_cancel()`` is polled before each
      file and after decoding; a cancelled run keeps finished results.
    """

    result = BatchConvertResult()
    if options is None:
        options = BatchConvertOptions()
    fmt, quality, max_edge = _normalise_convert_options(options)

    source_list = [Path(source).expanduser() for source in sources]
    if options.output_dir is not None:
        out_dir = Path(options.output_dir).expanduser()
    elif source_list:
        out_dir = _default_output_dir(source_list)
    else:
        return result

    result.output_dir = out_dir

    def _cancel_requested() -> bool:
        if should_cancel is None:
            return False
        try:
            return bool(should_cancel())
        except Exception:  # noqa: BLE001 - a broken callback must not kill the batch
            return False

    if not source_list:
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return result

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        message = f"无法创建输出文件夹：{_short_error(exc)}"
        result.failed = [BatchFailure(source, message) for source in source_list]
        return result
    if not out_dir.is_dir():
        message = "输出位置不是一个文件夹，请重新选择输出目录。"
        result.failed = [BatchFailure(source, message) for source in source_list]
        return result

    try:
        existing = _list_existing(out_dir)
    except OSError as exc:  # pragma: no cover - _list_existing already swallows
        result.failed = [
            BatchFailure(source, f"无法读取输出文件夹：{_short_error(exc)}")
            for source in source_list
        ]
        return result

    overwrite = bool(getattr(options, "overwrite", False))
    source_keys = {_path_key(source) for source in source_list}
    reserved: set[str] = set()
    ext = _FORMAT_EXT[fmt]
    total = len(source_list)

    for index, source in enumerate(source_list, start=1):
        if _cancel_requested():
            result.cancelled = True
            break
        if progress is not None:
            try:
                progress(index, total, source)
            except Exception:  # noqa: BLE001 - progress is cosmetic, keep converting
                pass
        try:
            if not source.is_file():
                raise FileNotFoundError(str(source))
            kind = kind_for_suffix(source.suffix)
            if kind is None:
                raise _UnsupportedSource()
            candidate = _choose_output_path(
                out_dir,
                source.stem,
                ext,
                reserved=reserved,
                existing=existing,
                source_keys=source_keys,
                overwrite=overwrite,
            )
            image = rendering.load_media(source, kind=kind, page=0)
            if _cancel_requested():
                # The decoded image is simply dropped; nothing has been written.
                result.cancelled = True
                break
            output = imaging.export_image(
                image,
                candidate,
                fmt=fmt,
                quality=quality,
                max_long_edge=max_edge,
            )
            output_path = Path(output)
            reserved.add(candidate.name.casefold())
            existing[candidate.name.casefold()] = False
            result.succeeded.append((source, output_path))
        except _UnsupportedSource:
            result.failed.append(
                BatchFailure(
                    source,
                    f"不支持转换这种文件类型：{source.suffix or '（无扩展名）'}。",
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the batch
            result.failed.append(BatchFailure(source, _convert_error_message(source, exc)))

    return result


# ---------------------------------------------------------------------------
# Batch rename — planning
# ---------------------------------------------------------------------------


@dataclass
class RenamePlanEntry:
    source: Path
    target: Path
    error: str | None = None  # 不为空表示这条不能执行


@dataclass
class RenamePlan:
    entries: list[RenamePlanEntry]
    template: str
    errors: list[str] = field(default_factory=list)  # 模板级错误

    @property
    def ok(self) -> bool:
        """True when the plan is non-empty and free of template/entry errors."""

        return (
            bool(self.entries)
            and not self.errors
            and all(entry.error is None for entry in self.entries)
        )

    def preview(self, limit: int | None = None) -> list[tuple[str, str]]:
        """Return ``(old_name, new_name)`` pairs (optionally only the first N)."""

        if limit is None:
            chosen = self.entries
        else:
            try:
                count = max(0, int(limit))
            except (TypeError, ValueError):
                count = 0
            chosen = self.entries[:count]
        return [
            (
                entry.source.name,
                entry.target.name if entry.target.name else "",
            )
            for entry in chosen
        ]


def _is_noop(entry: RenamePlanEntry) -> bool:
    """True when the rendered name is exactly the current name.

    ``str`` comparison is deliberate: ``Path`` equality on Windows ignores
    case, but ``Photo.JPG`` -> ``photo.JPG`` is a real, user-visible rename and
    must run through the two-phase machinery instead of being skipped.
    """

    return os.fspath(entry.source) == os.fspath(entry.target)


def _resolve_date(value: _date | datetime | str | None) -> _date:
    if value is None:
        return _date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return _date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"日期格式应为 YYYY-MM-DD：{value!r}") from None
    raise ValueError("date 参数应为 datetime.date、YYYY-MM-DD 字符串或 None。")


def _parse_template(template: str) -> tuple[list[str], list[str]]:
    """Validate the placeholder structure of a template.

    Returns ``(fields, errors)``; an empty *errors* list means the template is
    structurally sound.  Unknown placeholders, unsupported format specs,
    conversions and unbalanced braces are reported in Chinese.
    """

    if not template.strip():
        return [], ["模板不能为空，请填写例如 {name}_{n:03d} 的模板。"]
    try:
        pieces = list(string.Formatter().parse(template))
    except ValueError:
        return [], ["模板中的花括号不匹配，请检查 { 与 } 是否成对。"]
    fields: list[str] = []
    errors: list[str] = []
    for _literal, field_name, format_spec, conversion in pieces:
        if field_name is None:
            continue
        if field_name not in _PLACEHOLDER_NAMES:
            errors.append(f"未知占位符 {{{field_name}}}。{_PLACEHOLDER_HELP}")
            continue
        if conversion:
            errors.append(
                f"占位符 {{{field_name}}} 不支持格式转换（!{conversion}）。"
            )
            continue
        if field_name == "n":
            if format_spec:
                spec_ok = bool(_NUMBER_SPEC_RE.match(format_spec))
                if spec_ok:
                    try:
                        sample = format(0, format_spec)
                    except (ValueError, TypeError):
                        spec_ok = False
                    else:
                        spec_ok = bool(sample) and sample.isdigit()
                if not spec_ok:
                    errors.append(
                        f"序号格式 {{{field_name}:{format_spec}}} 不受支持，"
                        "请使用 {n} 或 {n:03d} 这样的补零写法。"
                    )
                    continue
        elif format_spec:
            errors.append(
                f"占位符 {{{field_name}}} 不支持格式说明（:{format_spec}）。"
            )
            continue
        fields.append(field_name)
    # Keep the first occurrence order, drop duplicate messages.
    return fields, list(dict.fromkeys(errors))


def _validate_stem_name(stem: str, ext: str) -> str | None:
    """Return a Chinese validation message for one rendered base name, or None."""

    if not stem:
        return "模板生成的文件名为空，请修改模板。"
    if not stem.strip():
        return "模板生成的文件名只有空格，请修改模板。"
    bad_chars = [ch for ch in _ILLEGAL_NAME_CHARS if ch in stem]
    if bad_chars:
        return "文件名包含 Windows 不允许的字符：" + " ".join(bad_chars) + "。"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stem):
        return "文件名包含不可见的控制字符，请修改模板。"
    if stem != stem.strip():
        return "文件名首尾不能有空格。"
    if stem.startswith(".") or stem.endswith("."):
        return "文件名首尾不能是点。"
    first_segment = stem.split(".", 1)[0]
    if first_segment.upper() in _RESERVED_NAMES:
        return f"文件名不能使用 Windows 保留名：{first_segment}。"
    if len(stem) + len(ext) > 255:
        return "文件名过长（文件名不能超过 255 个字符）。"
    return None


def plan_rename(
    sources: Sequence[Path],
    template: str,
    *,
    start: int = 1,
    date: _date | datetime | str | None = None,
) -> RenamePlan:
    """Build a dry-run rename plan; nothing on disk is changed.

    Supported placeholders: ``{name}`` (original stem), ``{n}`` (sequence
    number), ``{n:03d}`` (zero padded) and ``{date}`` (YYYY-MM-DD).  The source
    extension is always kept automatically.

    Template errors (unknown placeholder, malformed braces, empty template)
    are reported in ``plan.errors``.  Per-file problems (illegal Windows name,
    duplicate target, target already taken by a file outside this batch) are
    reported in ``entry.error``.  Swaps/chains between source files in the
    same batch are allowed; targets are compared case-insensitively.
    """

    source_list = [Path(source).expanduser() for source in sources]
    template_text = "" if template is None else str(template)
    try:
        start_number = int(start)
    except (TypeError, ValueError):
        raise ValueError("起始序号必须是整数。") from None
    if start_number < 0:
        raise ValueError("起始序号不能小于 0。")

    date_value = _resolve_date(date)
    date_text = f"{date_value.year:04d}-{date_value.month:02d}-{date_value.day:02d}"
    _fields, template_errors = _parse_template(template_text)
    if template_errors:
        entries = [
            RenamePlanEntry(source=source, target=Path(), error=template_errors[0])
            for source in source_list
        ]
        return RenamePlan(entries=entries, template=template_text, errors=template_errors)

    formatter = string.Formatter()
    entries: list[RenamePlanEntry] = []
    for index, source in enumerate(source_list):
        number = start_number + index
        ext = source.suffix
        error: str | None = None
        try:
            stem = formatter.vformat(
                template_text,
                (),
                {"name": source.stem, "n": number, "date": date_text},
            )
        except Exception as exc:  # noqa: BLE001 - report, never crash the preview
            stem = ""
            error = f"无法按模板生成文件名：{_short_error(exc)}"

        target = Path()
        if error is None:
            error = _validate_stem_name(stem, ext)
        if stem:
            try:
                target = source.with_name(stem + ext)
            except (ValueError, OSError):
                target = Path()
                if error is None:
                    error = "模板生成的文件名无效。"
        entries.append(RenamePlanEntry(source=source, target=target, error=error))

    # -- duplicate source files (the same path listed twice) ------------------
    seen_sources: dict[str, int] = {}
    for i, entry in enumerate(entries):
        key = _path_key(entry.source)
        if key in seen_sources:
            if entry.error is None:
                entry.error = "同一个源文件在列表中出现了多次。"
        else:
            seen_sources[key] = i

    source_keys = {_path_key(entry.source) for entry in entries}
    # A no-op entry (target == source) keeps its file in place; another entry
    # cannot move onto that name.
    noop_keys = {
        _path_key(entry.source)
        for entry in entries
        if entry.error is None and _is_noop(entry)
    }

    # -- duplicate targets within this batch ---------------------------------
    target_groups: dict[str, list[int]] = {}
    for i, entry in enumerate(entries):
        if entry.error is None:
            target_groups.setdefault(_path_key(entry.target), []).append(i)
    for indices in target_groups.values():
        if len(indices) > 1:
            for i in indices:
                entry = entries[i]
                if entry.error is None:
                    entry.error = f"与同批其他文件的目标重名：{entry.target.name}。"

    # -- target already exists on disk (case-insensitive) --------------------
    existing_cache: dict[str, dict[str, bool]] = {}
    for entry in entries:
        if entry.error is not None:
            continue
        if _is_noop(entry):
            continue  # unchanged name, nothing to check
        parent_key = _path_key(entry.target.parent)
        existing = existing_cache.get(parent_key)
        if existing is None:
            existing = _list_existing(entry.target.parent)
            existing_cache[parent_key] = existing
        if entry.target.name.casefold() in existing:
            target_key = _path_key(entry.target)
            # A target that is another source in this batch is fine — as long
            # as that source really moves away (not a no-op entry).
            if target_key in source_keys and target_key not in noop_keys:
                continue
            entry.error = f"目标文件已存在：{entry.target.name}。"

    return RenamePlan(entries=entries, template=template_text, errors=[])


# ---------------------------------------------------------------------------
# Batch rename — execution, history and undo
# ---------------------------------------------------------------------------


def rename_history_path() -> Path:
    """Default history location: ``app_data_dir()/rename_history.json``."""

    return config.app_data_dir() / "rename_history.json"


def _write_history(path: Path, payload: dict) -> str | None:
    """Atomically write the history JSON; returns an error message or None."""

    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temp, path)
    except OSError as exc:
        try:
            temp.unlink()
        except OSError:
            pass
        return _short_error(exc)
    return None


def _load_history(path: Path) -> tuple[dict | None, str | None]:
    if not path.is_file():
        return None, "没有可撤销的重命名记录。"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "重命名记录已损坏，无法撤销。"
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None, "重命名记录已损坏，无法撤销。"
    return data, None


def _plan_problems(plan: RenamePlan) -> list[BatchFailure]:
    """Turn a non-executable plan into a list of human-readable failures."""

    failures: list[BatchFailure] = []
    fallback = plan.entries[0].source if plan.entries else Path()
    for message in plan.errors:
        failures.append(BatchFailure(fallback, message))
    if not plan.errors:
        for entry in plan.entries:
            if entry.error:
                failures.append(BatchFailure(entry.source, entry.error))
    return failures


def _validate_entries_for_execution(entries: Sequence[RenamePlanEntry]) -> list[BatchFailure]:
    """Re-check a plan against the current disk state before touching anything."""

    problems: list[BatchFailure] = []
    for entry in entries:
        if entry.error:
            problems.append(BatchFailure(entry.source, entry.error))
    if problems:
        return problems

    seen_sources: set[str] = set()
    for entry in entries:
        key = _path_key(entry.source)
        if key in seen_sources:
            problems.append(
                BatchFailure(entry.source, "同一个源文件在列表中出现了多次，已取消重命名。")
            )
        seen_sources.add(key)
    if problems:
        return problems

    for entry in entries:
        try:
            is_file = entry.source.is_file()
        except OSError:
            is_file = False
        if not is_file:
            problems.append(
                BatchFailure(
                    entry.source,
                    f"找不到源文件：{entry.source.name}。它可能已被移动或删除。",
                )
            )
    if problems:
        return problems

    for entry in entries:
        name_error = _validate_stem_name(entry.target.stem, entry.target.suffix)
        if name_error:
            problems.append(BatchFailure(entry.source, name_error))
    if problems:
        return problems

    source_keys = {_path_key(entry.source) for entry in entries}
    noop_keys = {
        _path_key(entry.source) for entry in entries if _is_noop(entry)
    }

    target_groups: dict[str, list[int]] = {}
    for i, entry in enumerate(entries):
        target_groups.setdefault(_path_key(entry.target), []).append(i)
    for indices in target_groups.values():
        if len(indices) > 1:
            for i in indices:
                problems.append(
                    BatchFailure(
                        entries[i].source,
                        f"多个文件的目标名相同：{entries[i].target.name}。已取消重命名。",
                    )
                )
    if problems:
        return problems

    existing_cache: dict[str, dict[str, bool]] = {}
    for entry in entries:
        if _is_noop(entry):
            continue
        parent_key = _path_key(entry.target.parent)
        existing = existing_cache.get(parent_key)
        if existing is None:
            existing = _list_existing(entry.target.parent)
            existing_cache[parent_key] = existing
        if entry.target.name.casefold() in existing:
            target_key = _path_key(entry.target)
            if target_key in source_keys and target_key not in noop_keys:
                continue
            problems.append(
                BatchFailure(entry.source, f"目标文件已存在：{entry.target.name}。")
            )
    return problems


def _two_phase_move(
    moves: Sequence[tuple[Path, Path]], token: str
) -> tuple[bool, int | None, str | None, list[str]]:
    """Move each ``from -> to`` through a unique temp name, all-or-nothing.

    Returns ``(ok, failed_index, error_message, rollback_messages)``.  On
    failure every source path is restored as far as possible; anything that
    could not be restored is described in ``rollback_messages`` (including the
    temp name so the user can recover the file).
    """

    temps: list[Path] = []
    for i, (from_path, _to_path) in enumerate(moves):
        temp = from_path.parent / f".xingtu-rename-{token}-{i}.tmp"
        while temp.exists():
            token = uuid.uuid4().hex[:12]
            temp = from_path.parent / f".xingtu-rename-{token}-{i}.tmp"
        temps.append(temp)

    moved_to_temp = 0
    for i, (from_path, _to_path) in enumerate(moves):
        try:
            os.rename(from_path, temps[i])
        except OSError as exc:
            rollback: list[str] = []
            for j in range(moved_to_temp - 1, -1, -1):
                try:
                    os.rename(temps[j], moves[j][0])
                except OSError as rexc:
                    rollback.append(
                        f"无法恢复「{moves[j][0].name}」：{_short_error(rexc)}"
                        f"（文件暂存为 {temps[j].name}）"
                    )
            return False, i, _short_error(exc), rollback
        moved_to_temp += 1

    completed = 0
    for i, (_from_path, to_path) in enumerate(moves):
        try:
            os.rename(temps[i], to_path)
        except OSError as exc:
            rollback = []
            # 1) Put already-completed targets back under their temp names.
            for j in range(completed - 1, -1, -1):
                try:
                    os.rename(moves[j][1], temps[j])
                except OSError as rexc:
                    rollback.append(
                        f"无法暂存「{moves[j][1].name}」：{_short_error(rexc)}"
                    )
            # 2) Every temp file goes back to its original name.
            for j, (from_path, _to_path) in enumerate(moves):
                temp = temps[j]
                if temp.exists():
                    try:
                        os.rename(temp, from_path)
                    except OSError as rexc:
                        rollback.append(
                            f"无法恢复「{from_path.name}」：{_short_error(rexc)}"
                            f"（文件暂存为 {temp.name}）"
                        )
            # 3) Anything still sitting at a target (its temp restore failed):
            #    move it straight back to its free original name.
            for j in range(completed - 1, -1, -1):
                target_path = moves[j][1]
                source_path = moves[j][0]
                if target_path.exists() and not temps[j].exists():
                    if not source_path.exists():
                        try:
                            os.rename(target_path, source_path)
                        except OSError as rexc:
                            rollback.append(
                                f"无法恢复「{source_path.name}」：{_short_error(rexc)}"
                                f"（文件仍为「{target_path.name}」）"
                            )
                    else:
                        rollback.append(
                            f"「{source_path.name}」未能恢复：原位置已被其他文件占用"
                            f"（文件仍为「{target_path.name}」）"
                        )
            return False, i, _short_error(exc), rollback
        completed += 1

    return True, None, None, []


def execute_rename(
    plan: RenamePlan, *, history_path: Path | None = None
) -> tuple[list[tuple[Path, Path]], list[BatchFailure]]:
    """Execute a rename plan safely.

    Nothing runs unless ``plan.ok`` is true and the plan still matches disk
    state (sources exist, targets are free).  Files are first moved to unique
    temp names and then to their targets, so swaps (A→B, B→A) and chains work.
    Any failure rolls the whole batch back and is reported in the failures.
    Unchanged entries (target == source) are skipped quietly.

    On success the operation is written to ``history_path`` (default
    :func:`rename_history_path`) for :func:`undo_last_rename`.
    """

    history_file = (
        Path(history_path).expanduser() if history_path is not None else rename_history_path()
    )
    if not isinstance(plan, RenamePlan):
        raise TypeError("execute_rename() 需要一个 RenamePlan。")
    if not plan.ok:
        return [], _plan_problems(plan)

    entries = list(plan.entries)
    problems = _validate_entries_for_execution(entries)
    if problems:
        return [], problems

    effective = [entry for entry in entries if not _is_noop(entry)]
    if not effective:
        return [], []

    moves = [(entry.source, entry.target) for entry in effective]
    ok, failed_index, message, rollback_messages = _two_phase_move(
        moves, uuid.uuid4().hex[:12]
    )
    if not ok:
        failures: list[BatchFailure] = []
        for i, entry in enumerate(effective):
            if i == failed_index:
                failures.append(BatchFailure(entry.source, f"重命名失败：{message}"))
            else:
                failures.append(BatchFailure(entry.source, "前面的文件重命名失败，已恢复原名。"))
        fallback_source = (
            effective[failed_index].source
            if failed_index is not None and 0 <= failed_index < len(effective)
            else Path()
        )
        for text in rollback_messages:
            failures.append(BatchFailure(fallback_source, text))
        return [], failures

    successes = [(entry.source, entry.target) for entry in effective]
    payload = {
        "version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "undone": False,
        "undone_at": None,
        "entries": [
            {"source": str(entry.source), "target": str(entry.target)}
            for entry in effective
        ],
    }
    history_error = _write_history(history_file, payload)
    failures = []
    if history_error:
        failures.append(
            BatchFailure(
                history_file, f"文件已重命名，但撤销记录保存失败：{history_error}"
            )
        )
    return successes, failures


def undo_last_rename(
    history_path: Path | None = None,
) -> tuple[list[tuple[Path, Path]], list[BatchFailure]]:
    """Undo the most recent successful rename recorded in the history file.

    Returns ``(restored, failures)`` where each restored tuple is
    ``(current_path, restored_path)`` — the move that was actually performed.
    Undo is all-or-nothing and uses the same two-phase temp-name strategy, so
    swaps undo correctly.  Calling it twice is safe: the second call reports
    that the rename was already undone and touches nothing.
    """

    path = Path(history_path).expanduser() if history_path is not None else rename_history_path()
    data, load_error = _load_history(path)
    if load_error:
        return [], [BatchFailure(path, load_error)]
    assert data is not None
    if data.get("undone"):
        return [], [BatchFailure(path, "上一次重命名已经撤销过了，无需重复操作。")]

    raw_entries = data.get("entries") or []
    pairs: list[tuple[Path, Path]] = []  # (original source, current target)
    for item in raw_entries:
        if not isinstance(item, dict):
            return [], [BatchFailure(path, "重命名记录已损坏，无法撤销。")]
        src_raw = item.get("source")
        tgt_raw = item.get("target")
        if not isinstance(src_raw, str) or not isinstance(tgt_raw, str):
            return [], [BatchFailure(path, "重命名记录已损坏，无法撤销。")]
        if not src_raw.strip() or not tgt_raw.strip():
            return [], [BatchFailure(path, "重命名记录已损坏，无法撤销。")]
        src = Path(src_raw)
        tgt = Path(tgt_raw)
        if os.fspath(src) == os.fspath(tgt):
            continue  # legacy no-op entries are ignored (case-only renames are real)
        pairs.append((src, tgt))

    if not pairs:
        return [], [BatchFailure(path, "没有可撤销的重命名记录。")]
    if len({_path_key(src) for src, _tgt in pairs}) != len(pairs) or len(
        {_path_key(tgt) for _src, tgt in pairs}
    ) != len(pairs):
        return [], [BatchFailure(path, "重命名记录已损坏，无法撤销。")]

    problems: list[BatchFailure] = []
    for src, tgt in pairs:
        if not tgt.is_file():
            problems.append(
                BatchFailure(
                    tgt, f"无法撤销：找不到「{tgt.name}」，它可能已被移动或再次重命名。"
                )
            )
        elif _path_key(src.parent) != _path_key(tgt.parent):
            problems.append(BatchFailure(tgt, "重命名记录已损坏，无法撤销。"))
    if problems:
        return [], problems

    current_keys = {_path_key(tgt) for _src, tgt in pairs}
    existing_cache: dict[str, dict[str, bool]] = {}
    for src, tgt in pairs:
        parent_key = _path_key(src.parent)
        existing = existing_cache.get(parent_key)
        if existing is None:
            existing = _list_existing(src.parent)
            existing_cache[parent_key] = existing
        if src.name.casefold() in existing and _path_key(src) not in current_keys:
            problems.append(
                BatchFailure(src, f"无法撤销：原文件名「{src.name}」已被其他文件占用。")
            )
    if problems:
        return [], problems

    moves = [(tgt, src) for src, tgt in pairs]  # current -> restored
    ok, failed_index, message, rollback_messages = _two_phase_move(
        moves, uuid.uuid4().hex[:12]
    )
    if not ok:
        failures: list[BatchFailure] = []
        for i, (current, _restored) in enumerate(moves):
            if i == failed_index:
                failures.append(BatchFailure(current, f"撤销失败：{message}"))
            else:
                failures.append(BatchFailure(current, "撤销未完成，文件保持原样。"))
        fallback = (
            moves[failed_index][0]
            if failed_index is not None and 0 <= failed_index < len(moves)
            else path
        )
        for text in rollback_messages:
            failures.append(BatchFailure(fallback, text))
        return [], failures

    restored = [(tgt, src) for src, tgt in pairs]
    data["undone"] = True
    data["undone_at"] = datetime.now().isoformat(timespec="seconds")
    write_error = _write_history(path, data)
    failures = []
    if write_error:
        failures.append(
            BatchFailure(path, f"文件名已恢复，但更新撤销记录失败：{write_error}")
        )
    return restored, failures
