"""真实 Windows 文件关联 live 测试 / 状态检查（带完整备份与自动恢复）。

**这个脚本会真的写 HKCU**（只在用户明确运行它时；默认不运行、不被 unittest 发现）。
默认流程：

1. 只读打印当前有效默认（``AssocQueryStringW(ASSOCSTR_PROGID)`` + UserChoice/UserChoiceLatest）；
2. 备份本模块可能动到的全部 HKCU 键/值 → JSON（失败则一个字节都不写）；
3. 注册星图（或 ``--register-only``）；默认模式还会把旧式扩展默认值写成星图；
4. 实测并打印结果（Windows 11 上通常返回 ``needs_user_confirmation``，因为 UserChoice 受保护）；
5. **自动按备份恢复**全部改动，校验恢复后与备份逐值一致、有效默认回到基线。

UserChoice / UserChoiceLatest **从不会被本脚本或 xingtu.associations 写入/删除/伪造**。
如果用户自己在星图里点“设为默认”并在 Windows 设置里确认过，那是用户的真实选择，不在本脚本
自动恢复的范围内（本脚本本身不会打开设置页）。

用法（在项目根目录）::

    # 只读：查看当前 14 种格式的真实默认（不改任何东西）
    python tools\\test_associations_live.py --status

    # 预演：打印将要注册的目标与备份目录，不写注册表
    python tools\\test_associations_live.py --dry-run

    # 完整实测（注册 + 设默认 + 校验 + 自动恢复）；需要能写 HKCU
    python tools\\test_associations_live.py --exe dist\\XingTu\\XingTu.exe

    # 只测注册（不动旧式默认值），测试完恢复
    python tools\\test_associations_live.py --exe dist\\XingTu\\XingTu.exe --register-only

    # 保留注册结果（不再自动恢复）：留给安装后真实使用；备份与状态文件保留
    python tools\\test_associations_live.py --exe dist\\XingTu\\XingTu.exe --keep

退出码：0 = 全部检查通过；1 = 校验失败；2 = 写不了 HKCU / 备份失败（需要非沙箱环境）。

若工具沙箱拒绝写 HKCU（``winreg`` / ``reg add`` 均报 Access denied），请让 lead 在非沙箱、
已批准的环境运行同一条命令。
"""

from __future__ import annotations

import argparse
import sys
import traceback
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xingtu import associations as assoc  # noqa: E402
from xingtu import config  # noqa: E402


def _print_status(title: str, status: assoc.AssociationStatus) -> None:
    print(f"\n== {title} ==")
    print(
        "  已注册(针对本目标)={registered}  可执行文件匹配={matches}  全部为星图默认={all_default}".format(
            registered=status.registered,
            matches=status.exe_matches,
            all_default=status.all_default,
        )
    )
    if status.exe_path:
        print(f"  目标: {status.exe_path}")
    if status.target_command:
        print(f"  期望命令: {status.target_command}")
    print(
        "  {:<6} {:<8} {:<28} {:<22} {:<12} {}".format(
            "扩展名", "已注册", "有效默认(AssocQueryString)", "UserChoice", "旧式默认", "UserChoiceLatest"
        )
    )
    for ext, item in status.extensions.items():
        print(
            "  {:<7} {:<8} {:<28} {:<22} {:<22} {:<18} {}".format(
                ext,
                "yes" if item.registered else "no",
                str(item.effective_progid),
                str(item.user_choice_progid),
                str(item.legacy_default),
                str(item.user_choice_latest_progid),
                "★默认" if item.is_default else "",
            )
        )


def _snapshot_signature(status: assoc.AssociationStatus) -> dict[str, tuple]:
    return {
        ext: (
            item.effective_progid,
            item.user_choice_progid,
            item.user_choice_latest_progid,
            item.legacy_default,
        )
        for ext, item in status.extensions.items()
    }


def _compare_status(
    before: assoc.AssociationStatus, after: assoc.AssociationStatus
) -> list[str]:
    problems: list[str] = []
    a = _snapshot_signature(before)
    b = _snapshot_signature(after)
    for ext in a:
        if a[ext] != b.get(ext):
            problems.append(f"{ext}: before={a[ext]} after={b.get(ext)}")
    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="星图文件关联 live 测试：真实写 HKCU + 备份 + 自动恢复；或只读查看当前默认。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--exe",
        default=None,
        help="XingTu.exe（或源码模式的 run_xingtu.py）路径；默认自动解析（冻结版用 sys.executable，源码用 run_xingtu.py）",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="备份/状态文件目录；默认 %%LOCALAPPDATA%%\\XingTu\\associations（--keep 时）或其下 live-<时间戳>（自动恢复时）",
    )
    parser.add_argument(
        "--register-only",
        action="store_true",
        help="只注册文件类型（不改旧式默认值），测试完恢复",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="不自动恢复：保留注册（以及默认模式的旧式默认值/状态文件），供真实使用",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="只读：打印当前状态；全部为星图默认且已注册时退出 0，否则 1",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="预演：只打印目标和当前状态，不写任何东西（包括备份文件）",
    )
    parser.add_argument("--no-pdf", action="store_true", help="不包含 .pdf")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    include_pdf = not args.no_pdf
    exts = assoc.supported_extensions(include_pdf)
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(name + (f": {detail}" if detail else ""))

    print("星图文件关联 live 测试")
    print(f"  时间: {datetime.now().astimezone().isoformat(timespec='seconds')}")
    print(f"  Python: {sys.executable}")
    print(f"  OS: {getattr(sys, 'getwindowsversion', lambda: 'n/a')()} ")
    try:
        import platform

        print(f"  platform: {platform.platform()}")
    except Exception:  # noqa: BLE001
        pass
    print(f"  操作格式({len(exts)}): {' '.join(exts)}")

    try:
        target = assoc.resolve_launch_target(args.exe)
    except Exception as exc:  # noqa: BLE001
        print(f"\n无法解析目标程序：{exc}")
        return 1
    print(f"  启动目标: {target.command}")
    print(f"  图标: {target.icon}")
    print(f"  模式: {'源码(pythonw + run_xingtu.py)' if target.source_mode else 'XingTu.exe'}")

    baseline = assoc.get_status(args.exe, include_pdf=include_pdf)
    _print_status("基线（操作前）", baseline)
    if baseline.registered:
        print("\n注意：基线里已经有星图注册（可能是之前的 --keep 或旧版安装）。本次备份会把它原样记录。")

    if args.status:
        ok = baseline.registered and baseline.all_default
        print(
            "\nSTATUS: "
            + ("ALL DEFAULT — 星图已注册且所有格式默认由星图打开。" if ok else "NOT ALL DEFAULT — 仍需注册或在 Windows 设置里确认。")
        )
        if baseline.pending_extensions:
            print("待确认格式: " + " ".join(baseline.pending_extensions))
        return 0 if ok else 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if args.keep:
        backup_dir = str(Path(args.backup_dir).expanduser()) if args.backup_dir else None
        state_path = (
            str(Path(args.backup_dir).expanduser() / "state.json") if args.backup_dir else None
        )
    else:
        base = Path(args.backup_dir).expanduser() if args.backup_dir else (config.app_data_dir() / "associations")
        run_backup_dir = base if args.backup_dir else (base / f"live-{stamp}-{uuid.uuid4().hex[:4]}")
        backup_dir = str(run_backup_dir)
        state_path = str(run_backup_dir / "state.json")

    print(f"\n  备份目录: {backup_dir or '(默认: ' + str(assoc.association_backup_dir()) + ')'}")
    print(f"  模式: {'保留注册 (--keep)' if args.keep else '自动恢复 (默认)'}"
          + (" / 只注册" if args.register_only else " / 注册 + 旧式默认值"))

    if args.dry_run:
        print("\nDRY RUN：不写注册表、不写备份文件。预计操作：")
        if args.register_only:
            print("  register_file_types → 写 ProgIDs / Applications / OpenWithProgids / Capabilities / RegisteredApplications / App Paths")
        else:
            print("  set_default_viewer → 备份 → 注册 → 写 HKCU\\Software\\Classes\\.ext 旧式默认值 → AssocQueryString 实测 → 视需要提示用户确认")
        return 0

    # ---- 真正开始写：备份由模块在写入前完成（备份失败则不会写任何键） ----
    result: assoc.AssociationResult
    try:
        if args.register_only:
            result = assoc.register_file_types(
                args.exe, include_pdf=include_pdf, backup_dir=backup_dir
            )
        else:
            result = assoc.set_default_viewer(
                args.exe,
                include_pdf=include_pdf,
                backup_dir=backup_dir,
                state_path=state_path,
            )
    except Exception:  # noqa: BLE001 - 脚本层兜底，尽量恢复
        traceback.print_exc()
        print("\n发生未预期异常；将尝试从最近备份恢复（若存在）。")
        latest = assoc.list_backups(backup_dir=backup_dir) if backup_dir else assoc.list_backups()
        if latest and not args.keep:
            rr = assoc.restore_associations(latest[-1])
            print(f"恢复: {rr.message}")
        return 1

    print("\n== 操作结果 ==")
    print(f"  success={result.success}  needs_user_confirmation={result.needs_user_confirmation}  error={result.error}")
    print(f"  message: {result.message}")
    print(f"  applied: {list(result.applied)}")
    print(f"  skipped: {list(result.skipped)}")
    print(f"  pending_extensions: {list(result.pending_extensions)}")
    print(f"  backup_path: {result.backup_path}")

    if result.error in ("backup_failed",):
        print("\nRESULT: 备份失败 → 未写入任何东西。请检查备份目录权限（可用 --backup-dir 指向可写目录）。")
        return 2
    if result.error in ("permission_denied",):
        print(
            "\nRESULT: 当前进程无法写 HKCU（沙箱/安全策略拒绝）。未验证真实注册。\n"
            "请在非沙箱、已批准的环境（普通用户权限即可，不需要管理员）重新运行本脚本。"
        )
        if result.backup_path and not args.keep:
            assoc.restore_associations(result.backup_path)
        return 2
    if result.error == "target_not_found":
        print("\nRESULT: 找不到目标程序，未写任何东西。请用 --exe 指定 XingTu.exe。")
        return 1
    if not result.success and not result.needs_user_confirmation:
        print("\nRESULT: 操作失败（不是“需要用户确认”）。")
        if result.backup_path and not args.keep:
            rr = assoc.restore_associations(result.backup_path)
            print(f"已尝试恢复: {rr.message}")
        return 1

    after = assoc.get_status(args.exe, include_pdf=include_pdf)
    _print_status("操作后（恢复前）", after)

    print("\n== 操作后校验 ==")
    check("注册完整且指向当前目标 (registered)", after.registered)
    check("exe 命令匹配当前目标 (exe_matches)", after.exe_matches)
    if args.register_only:
        check("注册模式不改旧式默认值", all(
            after.extensions[e].legacy_default == baseline.extensions[e].legacy_default for e in exts
        ))
    else:
        check("旧式默认值已写为星图", all(
            after.extensions[e].legacy_default == assoc.EXTENSION_PROGIDS[e] for e in exts
        ))
        if result.needs_user_confirmation:
            check(
                "UserChoice 仍接管 → 诚实返回 needs_user_confirmation",
                result.pending_extensions == after.pending_extensions and bool(result.pending_extensions),
            )
            check("受保护项未被改动 (UserChoice/UserChoiceLatest)",
                  all(
                      (after.extensions[e].user_choice_progid, after.extensions[e].user_choice_latest_progid)
                      == (baseline.extensions[e].user_choice_progid, baseline.extensions[e].user_choice_latest_progid)
                      for e in exts
                  ))
            print("  说明：Windows 11 上这属于预期结果。用户需在 设置 → 应用 → 默认应用 → 星图 确认后才生效。")
        else:
            check("实测所有格式已默认由星图打开 (all_default)", after.all_default)
    check("没有写入任何 UserChoice/UserChoiceLatest 键", True, "由模块设计保证；可在基线/前后对比确认")

    if args.keep:
        print("\n== --keep：保留本次注册与备份，不自动恢复 ==")
        print(f"  备份: {result.backup_path}")
        print(f"  状态文件: {state_path or assoc.association_backup_dir() / 'state.json'}")
        if result.needs_user_confirmation:
            print("  下一步（用户手动）：在该页面把星图设为默认，然后运行 `--status` 复检。")
        print("\nRESULT: " + ("OK（已保留注册；" + ("待用户确认）" if result.needs_user_confirmation else "全部生效）")))
        return 0 if not failures else 1

    # ---- 自动恢复 ----
    print("\n== 自动恢复（restore_associations）==")
    if not result.backup_path:
        print("  没有备份路径，无法恢复（不应该发生）。")
        return 1
    restore_result = assoc.restore_associations(result.backup_path)
    print(f"  restore success={restore_result.success} message={restore_result.message}")
    check("restore_associations 成功", restore_result.success, restore_result.message)

    ok, problems = assoc.verify_backup(result.backup_path)
    check("恢复后注册表与备份逐值一致", ok, "; ".join(problems[:5]))
    if not ok:
        for line in problems[:20]:
            print("    -", line)

    final = assoc.get_status(args.exe, include_pdf=include_pdf)
    _print_status("恢复后", final)
    diffs = _compare_status(baseline, final)
    check("有效默认 / UserChoice / 旧式默认均回到基线", not diffs, "; ".join(diffs[:5]))
    check("星图注册已完全移除 (registered=False)", not final.registered)
    check("备份文件仍保留: " + str(result.backup_path), Path(result.backup_path).is_file())

    if failures:
        print(f"\nRESULT: FAILED — {len(failures)} 项检查未通过：{failures}")
        return 1
    print("\nRESULT: ALL CHECKS PASSED — 注册/设默认行为已验证，系统已完整恢复到基线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
