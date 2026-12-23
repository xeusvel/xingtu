# 参与星图

欢迎 Issue、Pull Request、格式建议和 bug 报告。这是一个 Windows 本地看图工具，项目优先保证
**稳定、轻量、可审查**；功能不是越多越好。

## 开始之前

- 目标平台：**Windows 10/11 x64**，**Python 3.12 x64**；测试在 Windows 11 上开发。
- 先读 [`README.md`](README.md)、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 与
  [`docs/TESTING.md`](docs/TESTING.md)。
- 视频模块不在项目范围（已明确不做）；请先看 `docs/REQUIREMENTS.md` 的“非目标”。

## 本地开发

```powershell
python tools\install_wheels.py      # 固定版本依赖 -> .deps
python run_xingtu.py                # 启动
python -m unittest discover -s tests -p 'test_*.py'   # 全量测试
```

GUI 测试请在离屏环境运行（见 `docs/TESTING.md`）。测试默认不需要管理员权限。

## 改动约定

- **核心层不导入 Qt**：`rendering.py`、`animation.py`、`imaging.py`、`batch.py`、`associations.py`
  应保持纯 Python/PIL，便于单测和无头 CLI 使用。
- **所有格式清单从 `config.py` 推导**：不要在关联/设置/扫描里手抄扩展名列表。
- **面向用户的文字用中文**，错误信息要能解释原因；不要直接把异常堆栈展示给用户。
- **不引入联网、遥测、账号、广告或云上传**；不把本机路径/用户名/密钥写进源码、测试或文档。
- **不要提交** `.deps/`、`dist/`、`build/`、`release/`、`artifacts/`、`vendor/`、日志、临时目录或
  用户数据；`.gitignore` 已覆盖大部分。二进制安装包作为 Releases 附件发布。
- **第三方组件**：新增依赖前先确认许可证与 Windows 兼容性，并在 `THIRD_PARTY_NOTICES.md`、
  `licenses/` 和 `tools/install_wheels.py` 中登记；不要加入未经许可的字体、图片或代码。
- **测试**：修 bug 请附回归测试；新增格式/UI 行为请更新 `docs/REQUIREMENTS.md`/`CHANGELOG.md`
  与相关测试。改 UI 时尽量用 `docs/screenshots/` 里的截图脚本验证浅色/深色两种主题。
- **截图/文档**：演示截图请用中性路径（例如 `XINGTU_CAPTURE_DEMO` 指向演示文件夹），不要把
  自己的用户名、桌面路径或其他个人信息带进仓库。

## 提交 Pull Request

1. 先开 Issue 描述问题（或确认已有 Issue），较大改动先讨论再动手。
2. 一个 PR 尽量只做一件事；说明“改了什么 / 为什么 / 怎么验证”。
3. 确保 `python -m unittest discover -s tests -p 'test_*.py'` 通过（无 RAW 大样本时允许
   `test_raw_when_sample_available` 跳过）。
4. 涉及界面的改动请附浅色/深色截图（可选）。
5. 提交信息清晰简洁即可；不需要签名/CLA。贡献的代码默认按本项目的 MIT License 发布。

## 报告问题

请尽量附上：

- 星图版本（设置 → 关于 / 发布包名），Windows 版本；
- 操作步骤，你期待什么，实际发生了什么；
- 涉及的格式（必要时提供一个可复现的最小文件，注意隐去隐私内容）；
- 是否有错误提示或截图。

资源管理器缩略图、默认应用相关的问题，请额外说明是否点过 UAC“启用”、是否已在 Windows
“默认应用”里确认星图。

## 安全与隐私

不要在本仓库/Issue 中上传个人信息、私人照片、访问令牌、证书私钥或未公开的漏洞细节。
普通使用问题可以直接开 Issue。星图没有服务端，也没有账号系统。

## 行为准则

保持友善、就事论事；不进行人身攻击、骚扰或歧视。维护者会删除不当内容并保留与贡献者
正常协作的空间。
