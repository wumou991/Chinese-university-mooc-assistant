# MOOC 助手（正式版 v1.1.0）

极简现代风格的桌面客户端：自动处理中国大学MOOC的弹题、讨论、文档浏览，支持视频倍速。

## 一分钟上手（关键）

1. 双击 `MOOC助手.exe`（首次可能弹安全提示：点「更多信息」→「仍要运行」）
2. 「API Key」页 → 填自己的 DeepSeek API Key → 保存 → 测试连接
3. **「功能」页 → 点「打开浏览器」按钮**（浏览器由程序自动弹出，不是自己开浏览器；弹出可能稍慢，请等几秒）
4. 打开需要的功能开关，启动后自动生效

## 功能

| 功能 | 说明 |
|---|---|
| 打开浏览器 | 启动底层程序并弹出已登录的专用浏览器（再点一次关闭） |
| 视频弹题自动作答 | 弹题识别、作答、提交、继续播放、答错学习 |
| 超神自动做讨论 | 课件讨论区逐章扫描自动回复（需在课件页面开启） |
| 超神自动看文档 | 逐章扫描文档，点进去再退出即完成（需在课件页面开启） |
| 视频倍速 + 伪造学习时长 | x10 倍速静音播放（测试中，开启需弹题已开启并确认免责弹窗） |
| 立即扫描讨论区 | 手动触发一次讨论扫描 |

## 界面

- 无边框圆角窗口；底部三个 Tab：功能 / API Key / 运行控制台
- 全程过渡动画（滑动切换、弹簧开关、水波纹按钮、折叠面板、状态呼吸灯）
- 启动时新版本会弹出「更新公告」，标题栏显示当前版本号

## 文件

```
app.py         GUI 主程序
mooc_web.py    核心功能（弹题/讨论/文档/倍速）
config.json    配置（API Key、浏览器、默认开关等）
icon.ico       应用图标
运行GUI.bat    开发模式启动（无黑框）
build.bat      一键打包 exe
CHANGELOG.md   版本更新记录
```

## 打包 exe

```bat
python -m pip install -U pyinstaller PySide6 playwright
python -m PyInstaller --noconsole --onefile --clean --name "MOOC助手" ^
  --icon icon.ico --collect-all playwright ^
  --add-data "mooc_web.py;." --add-data "config.json;." --add-data "icon.ico;." ^
  app.py
```

产物 `dist\MOOC助手.exe`；首次运行会解压 `mooc_web.py` / `icon.ico` / `config.json` 到 exe 同目录。

## 版本更新流程

每次更新/修 bug：把 `app.py` 里的 `VERSION` 上调，并在 `CHANGELOG` 字典最前面加新版本的说明；同时在 `CHANGELOG.md` 记录。用户打开新版本时会自动弹出对应公告。

## 分享版命名
分享版 exe 文件名带版本号：`MOOC助手-vX.Y.Z.exe`（当前 v1.0.1），每次更新同步改版本号和文件名。
