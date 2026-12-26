# 实时屏幕翻译（Windows · 免费）

每次启动 → 拖拽框选屏幕上一块区域 → 点「识别一次」→ RapidOCR 离线识别 → 免费在线翻译 / AI 翻译 → 底部控制条（或覆盖在原文位置）显示中文译文。
面向**游戏对话 / 软件界面**：底部控制条自带「重新框选 / 识别一次 / 设置 / 退出」按钮，**全程点按钮，不用记快捷键**；默认手动识别，平时不截屏，CPU 几乎为 0。

## 快速开始

```bash
git clone https://github.com/sherlockbdz/screen-translator.git
cd screen-translator
```

（也可以直接在 GitHub 页面点 Code → Download ZIP 解压。）

1. 双击 `install.bat`（自动挑选带 tkinter 的 Python、创建 `.venv` 并安装依赖，首次约 1~3 分钟）
2. （可选）双击 `selftest.bat`，确认依赖 / OCR / 翻译都正常
3. 双击 `start.bat` 启动（无黑框运行）
   - **每次启动都会自动弹出半透明遮罩**：按住鼠标左键拖一个矩形，框住游戏对话框 / 软件里外文所在的区域（Esc 或右键取消）
   - 框完会**自动识别并翻译一次**，译文显示在底部控制条；之后想再翻当前画面，点控制条上的蓝色「识别一次」按钮即可
   - 区域只在**本次运行内**记住（切换设置、显示模式、字号都不会丢），**退出程序即忘**，下次启动重新框

> 不想装 Python：直接到 [Releases](https://github.com/sherlockbdz/screen-translator/releases/latest) 下载 `ScreenTranslator.exe`（单文件，64 位 Windows，双击即用）；也可以按下方「打包成 exe」本地用 `build.bat` 一键生成。
> 仓库**不包含**任何 API Key；`config.json` 已在 `.gitignore` 中，首次运行自动生成。想预先配置可复制 `config.example.json` 为 `config.json` 再改。

> 游戏请使用**无边框窗口 / 窗口化**模式，独占全屏会挡住所有置顶窗口。
> 想看到控制台输出或排错时用 `debug.bat` 启动；出错的详细信息写入 `error.log`。
> 点控制条「设置」按钮可配置 AI Key、识别方式、显示模式、重新框选、查看可选热键。

## 界面按钮（推荐，不用记快捷键）

底部控制条（字幕模式即译文条；覆盖模式下作为常驻控制条）底部一排按钮：

| 按钮 | 作用 |
| --- | --- |
| **重新框选** | 弹出全屏遮罩，重新拖拽选择翻译区域；框完自动识别一次 |
| **识别一次** | 立即截取当前区域 → OCR → 翻译（手动模式平时不动，就靠它触发） |
| **设置** | 打开设置窗口（AI Key / 识别方式 / 显示模式 / 区域 / 可选热键） |
| **退出** | 保存配置并退出程序（区域不保存） |

控制条可鼠标拖动；右键菜单里还有：暂停 / 继续监听、隐藏 / 显示译文、放大 / 缩小字号、是否显示原文。

### 可选热键（记不住可以完全不用，按钮都能操作）

| 热键 | 作用 |
| --- | --- |
| `Ctrl+Alt+S` | 打开设置界面 |
| `Ctrl+Alt+R` | 框选 / 重新框选翻译区域（Esc 或右键取消） |
| `Ctrl+Alt+T` | 识别一次当前区域并翻译 |
| `Ctrl+Alt+P` | 暂停 / 继续监听 |
| `Ctrl+Alt+H` | 隐藏 / 显示译文（隐藏时同时暂停） |
| `Ctrl+Alt+↑` / `↓` | 放大 / 缩小译文字号 |
| `Ctrl+Alt+Q` | 退出 |

## 设置界面

点控制条「设置」按钮（或按 `Ctrl+Alt+S`、右键菜单「设置…」）打开，分为五块：

1. **翻译服务（AI / Key）**：填写接口地址（如 `https://open.bigmodel.cn/api/paas/v4`）、API Key、模型名（推荐 `glm-4-flash`），可点「测试连接」验证后「保存并应用」；三项留空则只用内置免费在线源。
2. **识别方式**：`点按钮识别（推荐）`：平时不截屏不识别，CPU 几乎为 0，点「识别一次」才翻译一次 / `自动识别`：后台持续截屏比对画面变化并自动翻译，较吃 CPU。
3. **显示模式**：`底部字幕` / `覆盖原文`（半透明盖在框选区域上，底部控制条仍保留按钮）。
4. **识别区域**：显示当前区域尺寸与坐标（仅本次运行有效），点「重新框选」直接进入框选遮罩。
5. **快捷键（可选）**：列出所有全局热键，不需要可忽略。

设置修改后立即生效并写入 `config.json`；**识别区域不写入**。

## 工作方式

- **触发（默认手动）**：启动后框选一次区域，之后只有点「识别一次」才截屏+OCR+翻译；空闲时后台线程只等待事件，实测 CPU 占用约 0.3%（单核占比）。切到自动模式才会每 0.3 秒截屏做变化检测。**同一画面重复点击「识别一次」会直接复用上次识别结果**（画面签名一致时不再跑 OCR，秒出译文）。
- **截屏**：`mss` 只抓你框选的那一小块区域（区域越大 OCR 越慢，尽量只框文字块）
- **自动模式的变化检测**：与上次 OCR 时的画面做灰度比较；平均差、显著变化像素占比任一超阈值才跑 OCR
- **识别**：RapidOCR（PP-OCR ONNX 离线模型，中英文），按坐标把碎片合并成整句；文字识别只重跑新增或内容变化的行
- **省 CPU 的几处处理**：onnxruntime 推理线程限制为 4（默认会用满所有物理核，整屏识别时 CPU 飙到 6~12 核）；文字检测改为长边 ≤1280 等比缩小（RapidOCR 默认会把短边放大到 736，小区域也会被放大数倍）；OpenCV 线程限制为 2。实测整屏 2560×1440 一次识别：CPU 累计从 ~33 核秒降到 ~11 核秒，耗时从 5.2 秒降到 2.2 秒；小区域（800×300）从 0.23 秒降到 0.08 秒。
- **防抖**：自动模式下同一文本稳定后才翻译；OCR 连续为空（对话消失）自动清空字幕
- **翻译**：不阻塞截屏/OCR：新文本交给后台翻译线程，新文字出现时旧译文自动丢弃。在线接口**可用源并发竞速**，谁先返回用谁，失败的源熔断（429 限流 6 秒、超时 15 秒，其余 3 分钟），连接复用（keep-alive）：

  | 源 | 说明 |
  | --- | --- |
  | `bing` | Bing 网页版翻译（cn.bing.com），国内首选 |
  | `tencent` | 腾讯 TranSmart 交互翻译，国内可用 |
  | `mymemory` | MyMemory 公共接口，免注册；匿名每天有字符限额，长文本会切段并发请求 |
  | `google` | 谷歌翻译接口，国内一般需要代理 |
  | `libre` | LibreTranslate（可选，在 `libre_urls` 填实例地址，可自建） |
  | `openai` | OpenAI 兼容接口（可选，在 `openai` 里填 base_url / api_key / model）。可接智谱 / 硅基流动等云端模型，或本机 Ollama |

  **熔断**：某个源失败后暂时不再尝试它——限流 429 只冷却 6 秒、超时 15 秒，其余（认证失败、配额用尽等）3 分钟；普通源之间并发竞速，先用先返回的先。译文缓存在 `cache.json`，同一句话再次出现直接秒出。**点「识别一次」会清空冷却**，手动重试不会被之前的失败挡住。

  **AI 优先（配置了 `openai` 时自动生效）**：先单独请求 AI，最多等 2.2 秒；若 AI 还没返回，就同时拉起普通源一起竞速，谁先给出译文用谁（AI 事后返回的结果丢弃）。**长文本自动分块**：按句切成 ≤600 字的小块、最多 2 路并发请求（实测 4 路并发会被智谱免费档直接 429），单块超时按长度放宽到 8~45 秒；碰到 429 退避重试最多 3 次（1s/2s/3s），超时或连接抖动重试 1 次。**智谱模型自动降级**：配置的模型（如 `glm-4.5-flash`）限流/超时/报错时，自动换 `glm-4-flash` 再试（实测 `glm-4-flash` 免费、稳定：短句 0.8~2 秒，1000 字约 5 秒）。**失败自动重试**：整次翻译失败后会再自动重试一次（状态栏提示「正在自动重试」），仍失败才报错并提示再点「识别一次」。

  **免费 AI 翻译配置示例（智谱）**：

  ```json
  "openai": {
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "api_key": "你的智谱 API Key",
    "model": "glm-4-flash"
  }
  ```

  `providers` 不用改，配置好后 AI 自动优先。模型名以智谱控制台当前免费列表为准（推荐 `glm-4-flash`，速度快、限流少）；key 在 open.bigmodel.cn 控制台「API Keys」页创建。

## config.json 常用配置

首次运行后生成在程序目录，改完重启 `start.bat` 生效。

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `region` | 不保存 | 识别区域 `[left, top, width, height]`；**只在本次运行内记住，不写入 config.json**，每次启动重新框选 |
| `recognition_mode` | `"manual"` | 识别方式：`manual` 点「识别一次」才识别（省 CPU）/ `auto` 自动监听画面变化 |
| `display_mode` | `"bar"` | 显示模式：`bar` 底部字幕条 / `overlay` 覆盖在识别区域上 |
| `target_lang` | `"zh-CN"` | 目标语言：`zh-CN` / `zh-TW` / `en` / `ja` / `ko` … |
| `source_lang` | `"auto"` | 源语言，一般保持 auto |
| `providers` | `["bing","tencent","mymemory","google"]` | 翻译源优先级 |
| `capture_interval` | `0.3` | 截屏轮询间隔（秒） |
| `diff_threshold` | `3.0` | 画面变化阈值（平均灰度差），越小越灵敏（0-255） |
| `diff_pixel_ratio` | `0.0006` | 显著变化像素占比阈值；整屏里小范围文字变化靠它触发 |
| `ocr_min_score` | `0.55` | OCR 置信度下限 |
| `ocr_max_side` | `2560` | OCR 前把区域缩到此边长以内（0=不缩放）；越大越清晰但越慢 |
| `ocr_det_side` | `1280` | 文字检测时把长边缩到此值以内（0=不缩放）；越小越快越省 CPU，越大越利于小字；小区域不受影响 |
| `ocr_threads` | `4` | OCR 推理线程上限（0=自动取 min(4, 核数)）；越小越省 CPU、不卡系统，越大越快 |
| `stabilize` | `1` | 同一文本连续出现 N 次才翻译；**打字机效果对话可设 2** |
| `max_chars` | `1200` | 单次翻译最大字符数（整屏文字翻不全时改大；越大越慢、越耗免费额度） |
| `clear_after_empty` | `2` | 连续 OCR 为空几次后清空字幕 |
| `auto_hide_seconds` | `30` | 译文多久无新内容自动隐藏（0=常驻） |
| `font_size` / `source_font_size` | `26` / `16` | 译文 / 原文字号（像素）；`show_source` 控制是否显示原文行 |
| `bar_width_ratio` | `0.72` | 字幕条宽度占屏幕比例 |
| `bar_bottom_margin` | `64` | 默认位置距底部像素 |
| `bar_alpha` / `bg_color` / `fg_color` | `0.85` / `#10131a` / `#f8fafc` | 透明度与配色（字幕条与覆盖面板共用；覆盖面板较小时字号会自动缩小以适应区域） |
| `bar_pos` | `null` | 拖动字幕条后自动记录的位置 |
| `hotkeys` | 见上表 | 全局热键，改成空字符串则不注册 |

## 常见问题

- **框选后没反应 / 一直显示"区域已选好，点击识别一次"**：这是默认的手动模式——点控制条上的蓝色「识别一次」按钮（或按 `Ctrl+Alt+T`）才会识别；确认框选区域里有清晰文字（尽量只框对话框文字块，不要框整屏）；看 `error.log`。
- **提示"翻译失败：所有翻译源暂不可用"（识别失败最常见的原因）**：不是你点错了，而是文字太多或网络问题——
  - 以前选整屏时一次送出上千字，智谱 AI 一段生成要 20 秒以上导致超时，免费源又在当前网络被 403/429 拦；现在已改成**分块翻译（≤280 字/块、最多 2 路并发、单块超时放宽、429 自动退避重试）**，整屏文字也能出结果（可能 10~20 秒）；
  - 仍报错时：看 `error.log` 最后一行的各源原因；缩小框选区域重试；或在「设置」里确认智谱 Key/模型可用、网络通畅。
- **觉得慢**：
  - 区域越小越快：只框文字那块（如 800×200）OCR 约 0.5 秒；整屏第一次 5~8 秒；
  - 翻译走 AI 时 1~10 秒不定（免费档波动）；普通免费源 0.7~1.5 秒。译文有缓存，同一句再次出现秒出；
  - 不需要自动跟随就保持默认「点按钮识别」，别切自动模式。
- **CPU 占用高**：默认就是「点按钮识别」手动模式，平时不截屏（实测空闲约 0.3% 单核）；只有切到「自动识别」才每 0.3 秒截屏，整屏区域会明显吃 CPU——区域框小一点或切回手动。
- **每次启动都要重新框选？** 是的，这是有意设计：区域只在本次运行内记住（切换设置/显示/字号都不丢），退出即忘。不想重框就退出前别关程序、或别频繁重启。
- **重复双击启动**：程序带单实例锁，第二次启动只会弹出提示框（列出当前热键），不会再叠出一个进程；点确定即可。若旧实例卡死，用任务管理器结束 `ScreenTranslator.exe` 再启动。
- **全屏游戏看不到控制条**：改用无边框窗口 / 窗口化；或者把游戏设成"窗口化全屏"。
- **想完全离线 / 无日限额**：
  - 本地跑 LibreTranslate：`pip install libretranslate && libretranslate`，然后把 `"libre_urls": ["http://127.0.0.1:5000"]` 填进 config.json；
  - 本地跑 Ollama（如 `ollama run qwen2.5:7b`），在 config 的 `openai` 填 `base_url: "http://127.0.0.1:11434/v1"`、`api_key: "ollama"`、`model: "qwen2.5:7b"`。
- **游戏里热键无效**：热点键只是可选项；直接用控制条按钮或右键菜单即可。部分游戏以管理员权限运行，需要管理员身份启动本程序热键才生效。
- **多显示器**：框选遮罩覆盖整个虚拟桌面；控制条默认出现在主屏底部，可拖到任意副屏（位置会记住）。

## 参考的同类开源项目

做这个工具时对照过下面这些 GitHub 开源项目（都是「选区/截屏 → OCR → 翻译 → 叠加显示」思路）：

- [ramjke/Translumo](https://github.com/ramjke/Translumo)（C#，~6k★）：游戏实时屏幕翻译代表项目，选区域 + OCR + 翻译 + 覆盖层；它的「区域固定后持续显示、控制按钮在界面上」的交互是本项目底部控制条按钮布局的参考。
- [Hon-Lu/OverTranslate](https://github.com/Hon-Lu/OverTranslate)（C#）：Windows 屏幕翻译覆盖层，支持覆盖在原文上显示；对应本项目的「覆盖原文」显示模式。
- [DeskTranslate/DeskTranslate](https://github.com/DeskTranslate/DeskTranslate)（Python + RapidOCR + Qt）：同样用 RapidOCR / ONNX 离线识别 + 可配置翻译源 + 覆盖层，验证了 Python 技术栈可行。
- [jabrailkhalil/clickntranslate](https://github.com/jabrailkhalil/clickntranslate)（Python）：OCR + 多翻译源 + 快捷键/托盘；本项目保留少量可选热键同时以界面按钮为主。
- [ciddwd/overlay-translator](https://github.com/ciddwd/overlay-translator)（Android/Kotlin，~1.6k★）：管线解耦（截屏 / OCR / 翻译 / 显示各自独立、单环节失败可兜底）与重复画面跳过的思路，对应本项目多源竞速 + 熔断 + 缓存。

本项目是独立的 Python 实现（mss + RapidOCR + tkinter + 多源翻译），未复制上述项目的代码。

## 打包成 exe（免装 Python）

预编译好的单文件 exe 见 **[Releases → ScreenTranslator.exe](https://github.com/sherlockbdz/screen-translator/releases/latest)**（约 107 MB，直接双击运行，无需装 Python）。

仓库源码不提交打包产物（超出 Git 仓库建议体积）。改完代码后想自己重新打包：

1. 先按「快速开始」完成 `install.bat`
2. 双击 `build.bat`，约 1 分钟，产物在 `dist\ScreenTranslator.exe`（单文件，64 位 Windows）

- 生成后**直接双击即可运行**，不需要装 Python 和 `.venv`；第一次运行会解压到临时目录，启动比源码版慢 5~8 秒，属正常现象。
- **`config.json` 放在 exe 同目录**才会被读取（识别方式、显示模式、AI Key 等；识别区域不保存）。没有 config 时首次运行会自动生成默认配置并弹出框选遮罩。**这个文件里可能有你的 API Key，不要把它发给别人或提交到 Git。**
- `cache.json`、`error.log`、`selftest.log` 也会生成在 exe 同目录。
- 无控制台运行，自测看结果：`ScreenTranslator.exe --selftest` 后打开同目录 `selftest.log`（退出码 0 为全部通过）。
- 手动打包命令：`.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name ScreenTranslator --collect-all rapidocr_onnxruntime --collect-all onnxruntime app.py`。把 `--onefile` 换成 `--onedir` 可得到文件夹版，启动快很多（2~3 秒），但需要整个文件夹一起拷贝。

## 文件结构

```
screen-translator/
├─ app.py               主程序：框选、截屏、OCR、字幕条/覆盖面板、设置界面、热键、菜单
├─ translate.py         免费翻译源 / AI 优先（多源兜底 + 熔断 + 缓存）
├─ requirements.txt     依赖清单
├─ install.bat          一键安装（自动选带 tkinter 的 Python + 建 .venv）
├─ start.bat            启动（pythonw 无黑框）
├─ debug.bat            带控制台启动（排错用）
├─ selftest.bat         自测依赖 / OCR / 翻译
├─ build.bat            打包成单文件 exe（输出到 dist\）
├─ config.example.json  配置模板（AI 接口 / Key 留空）
├─ LICENSE              开源协议（MIT）
├─ config.json          运行配置（首次运行自动生成，已在 .gitignore 中忽略）
├─ cache.json           翻译缓存（自动生成，已忽略）
├─ error.log            错误日志（有错误时才出现，已忽略）
└─ dist\                打包输出目录（已忽略）
```

## 开源协议

[MIT License](LICENSE) © 2026 sherlockbdz

## 自测命令

```bat
.venv\Scripts\python.exe app.py --selftest
.venv\Scripts\python.exe app.py --demo 6        :: 只看字幕条样式，6 秒后退出
.venv\Scripts\python.exe translate.py           :: 单独测各翻译源连通性
```
