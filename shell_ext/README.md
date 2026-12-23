# 星图资源管理器缩略图扩展

让 Windows 资源管理器为 **PSD / AI / PDF** 显示由星图生成的缩略图。

## 目录里有什么

- `XingTu.ShellExt.dll`：.NET Framework 4.8 的 COM 缩略图处理程序（AnyCPU）。
  实现 `IThumbnailProvider`，初始化接口支持 `IInitializeWithStream`、`IInitializeWithItem` 和
  `IInitializeWithFile`。实际解码交给星图的无头命令行：
  `XingTu.exe --thumb <输入文件> <输出 PNG> <最大边长>`。
- `install_admin.ps1`：用管理员权限把处理程序注册到 `HKLM\Software\Classes`，以及
  星图的 `XingTu.PSD` / `XingTu.AI` / `XingTu.PDF` ProgID 和 `.psd/.ai/.pdf` 的缩略图槽位。
  支持 `-Uninstall` 和 `-DryRun`。
- `bin/`（运行 `build.ps1` 后生成）：`XingTu.ShellExt.dll`、`DirectProbe.exe`（不写注册表，
  直接调用处理程序）、`ShellProbe.exe`（`com/item/shell/assoc` 四种探测方式）。这些只用于
  开发验证，不随安装包分发。打包前把 `bin\XingTu.ShellExt.dll` 复制到 `shell_ext\`。
- `logs/`：开发期探测日志与备份（不随安装包分发）。

## 为什么需要管理员权限

Windows 11 的缩略图宿主（`prevhost`）**不会加载只写在 `HKCU\Software\Classes\CLSID` 下的
进程内 COM 服务器**。本机实测：只写 HKCU 时，`IShellItemImageFactory` 不会调用处理程序
（没有 `provider.log`、返回 `0x8004B200`）；而直接注册 COM 类并由探针加载时，同一个 DLL
可以正常返回 PSD/PDF/AI 缩略图。因此正式注册必须写 `HKLM`，需要管理员确认一次。

另外，Windows 的缩略图处理程序按**有效文件关联**的 ProgID 查找。星图的处理程序挂在
`XingTu.PSD` / `XingTu.AI` / `XingTu.PDF` 上；请先在右上角“设置”里点“设为默认”，
并在 Windows 11 的“默认应用”里确认星图；之后资源管理器就会用星图的处理程序生成这些
格式的缩略图。扩展同时也会尝试 `.psd/.ai/.pdf` 的扩展级与 `SystemFileAssociations` 槽位，
但这些槽位在 Windows 11 上不一定被采用（已实测扩展级不够）。

## 使用

1. 安装版或完整绿色版里，打开星图 → 右上角“设置” → “资源管理器缩略图”卡片 →
   “启用资源管理器缩略图”。Windows 会弹出管理员确认（UAC），点“是”。
2. 如果还没把星图设为默认：在同一设置页点“设为默认”，在 Windows“默认应用”里
   确认星图，然后回来点“刷新状态”。
3. 重新打开资源管理器文件夹；如果还显示旧图标，重启资源管理器或清除缩略图缓存。

也可在管理员 PowerShell 中直接运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install_admin.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File install_admin.ps1 -Uninstall
```

`-DryRun` 可以只查看将要写入的注册表键，不需要管理员权限。

## 验证记录（开发期）

- `XingTu.DirectProbe.exe stream tests\fixtures\sample.psd 256 out.png`：
  生成 256×192 的 RGBA PNG，像素与输入一致（蓝底 `BGR=200,120,30`）；
  `sample.pdf`、`ai_compatible.ai` 也能正确生成。
- COM 类通过 HKCU 注册时，`ShellProbe com` 可以激活为 `XingTu.ShellExt.ThumbnailProvider`；
  `ShellProbe item` 的失败只是因为探测程序里的接口类型来自另一个程序集（.NET 类型身份不同），
  不代表处理器失败。
- 把处理程序临时挂到 HKCU 的扩展级、SystemFileAssociations、星图 ProgID、当前有效 ProgID
  后，`ShellProbe shell sample.psd` 都没有调用处理器（`0x8004B200`）；对 JPG/GIF 的原生缩略图
  调用正常。结合上文，判断为 HKCU CLSID 不被缩略图宿主采纳。
- 由于当前开发会话没有管理员权限（UAC 过滤令牌），**HKLM 注册后的资源管理器实测尚未完成**；
  已完成的是处理程序本身（直接调用）、HKCU 注册表/候选排查、管理员脚本的 `-DryRun` 与语法/
  非管理员拒绝路径测试。最终是否能被 Explorer 采用，需要在管理员确认后验证。

## 限制

- 处理程序只处理 `.psd`、`.ai`、`.pdf`；JPG/PNG/GIF/WebP 等由 Windows 原生缩略图引擎负责，
  不覆盖，避免拖慢普通文件夹。
- 首次生成某个文件的缩略图需要启动一次星图的无头进程（通常 0.3–2 秒，PSD 用快速路径约
  1–2 秒），之后使用 `%LOCALAPPDATA%\XingTu\shell_thumbs` 缓存。
- 无合并预览的 PSD 仍要走 psd-tools 合成，可能较慢；生成失败时返回失败让资源管理器回退。
- `.ai` 仅支持 PDF 兼容保存的 AI 文件；不兼容的 AI 会显示回退图标。
- 扩展不会修改默认打开方式；这由星图文件关联模块负责。
