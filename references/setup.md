# 装 Python，或不装时的退路

什么时候读：三个命令都找不到 Python、Windows 上 `python` 只弹出应用商店、或用户不想装时。

**先确认有 Python（3.8 以上，只用标准库）**——用户打开页面不需要它，只有你写文件、自检时要：

1. 依次试 `python3 --version` → `python --version` → Windows 上 `py -3 --version`；哪个报出 `Python 3.x` 就用哪个替换上面命令里的 `python3`。
   ⚠ Windows 上 `python` 可能是**应用商店的占位程序**：没有版本号输出、或弹出商店页面 —— 这等于没有。
2. 都没有：**先问用户**「要装一下 Python 吗？只用来让我维护这个文件，装一次就行」，同意后：
   - Windows：`winget install -e --id Python.Python.3.12`（没有 winget 就引导他去 python.org 下载安装包，安装时勾选「Add python.exe to PATH」）
   - Mac：`xcode-select --install`（装苹果开发者工具会带上 python3），或 `brew install python`
   - Linux：发行版自带；没有就 `sudo apt install python3` 之类
   装完**新开一个终端**再试第 1 步（PATH 要重新加载）。
3. 用户不想装：仍可用，但你只能直接改数据岛（`<script id="rb-data">` 里的 JSON）——字符串里不许出现 `</`（写成 `<\/`），改完请用户手动刷新页面（这条路不更新版本文件，页面不会自己刷新）：**页面打开时自己会检查，坏了顶部会亮红条**（见 `page.md` 的「页面自检」）。这是退路，不是常规做法。

脚本的输出在 Windows 的 GBK 管道里会把 ✓ / ⚠ / ✗ 换成 [通过] / [提醒] / [错误]，意思一样。
