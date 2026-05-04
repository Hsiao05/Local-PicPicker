# Image Picker & Viewer / 图片查看与选图工具

A lightweight local image picker and viewer built with Python + Flask, with tag/rating/note workflows designed for fast manual curation.

一个基于 Python + Flask 的本地图片查看与选图工具，支持标签、评分、备注与导出流程，适合手动筛图与素材管理。

---

## Features / 功能特性

### Core browsing / 基础浏览

- Thumbnail mode, viewer mode, tag-browser mode
- Keyboard shortcuts for fast navigation and mode switching
- Wheel zoom + mouse drag pan in viewer mode
- Optional hide of exported images

- 缩略图模式 / 大图模式 / 按标签浏览模式
- 键盘快捷键快速切换与翻图
- 大图模式支持滚轮缩放与鼠标拖拽平移
- 可隐藏已导出图片

### Metadata workflow / 元数据工作流

- Per-image rating (custom min/max/default scale)
- Per-image tags (create/rename/delete/color)
- Per-image notes with auto-save to local `notes.txt`
- Batch operations in multi-select mode:
  - Set one rating value for selected images
  - Toggle tags for selected images
  - Append note text to all selected images

- 每张图片支持评分（可自定义最小/最大/默认值）
- 每张图片支持标签（新建/重命名/删除/颜色）
- 每张图片支持备注，自动保存到本地 `notes.txt`
- 多选模式下支持批量操作：
  - 批量统一设置评分
  - 批量添加/取消标签
  - 批量把备注追加到所选图片末尾

### Export and local integration / 导出与本地集成

- Export by tag into subfolders under current image directory
- “Reveal in local folder” (best effort select current file)
- “Open file by system default app”
- Clear cache + shutdown (keeps notes)

- 按标签导出到当前图库目录下的子文件夹
- “在本地文件夹显示”（尽量直接定位并选中当前图片）
- “默认方式打开”当前图片
- 清除缓存并退出（保留备注）

### Multi-instance support / 多开支持

- Auto-select free localhost port (avoids hardcoded 5000 conflicts)
- Startup dialog to choose image root folder per instance

- 自动选择可用本地端口（避免固定 5000 冲突）
- 启动时可为每个实例选择不同图库目录

---

## Screens and interaction / 界面与交互

### Modes / 模式

- **Grid (缩略图/总览)**: fast scan, single/multi-select, double-click to viewer
- **Viewer (大图)**: detailed inspection, pan/zoom, fit/fullscreen
- **Tags (按标签浏览)**: grouped browsing by tag with untag button

### Multi-select logic / 多选逻辑

- Ctrl (or Cmd on macOS): add/remove individual selection
- Shift: range selection by visual order
- Plain click without modifiers: exit multi-select and return to single-item details
- Number badge appears **only in multi-select mode**

- Ctrl（macOS：Cmd）：增量多选/取消
- Shift：范围选择
- 不按键盘，直接点击：退出多选并恢复单图信息展示
- 数字角标仅在多选模式显示

---

## Project structure / 项目结构

```text
image_picker.py        # Single-file app (backend + embedded frontend)
```

Runtime data files are created in the selected image folder:

运行时文件会创建在“当前选择的图片目录”中：

```text
.image_picker.json     # Ratings/tags/settings metadata
.image_picker_thumbs/  # Generated thumbnail cache
notes.txt              # Auto-saved notes (filename + text blocks)
```

---

## Requirements / 环境要求

- Python 3.9+
- `flask`
- `pillow`

Install dependencies:

安装依赖：

```bash
pip install flask pillow
```

---

## Quick start / 快速开始

```bash
python image_picker.py
```

On startup, a dialog lets you choose:

启动时会弹出目录选择对话框：

- Manual folder selection / 手动选择文件夹
- Program folder (default) / 程序所在文件夹（默认）

You can also pass a folder path via CLI argument:

也可以通过命令行参数直接指定图片目录：

```bash
python image_picker.py /path/to/your/images
```

---

## Keyboard shortcuts / 快捷键

- `S` / `D` / `F`: switch Grid / Viewer / Tags
- `Space`: toggle between browsing mode and viewer
- `←` `→` `↑` `↓` `PageUp` `PageDown`: previous/next image
- `W`: fullscreen
- `E`: fit-to-view
- `-` `=`: zoom out/in
- `I` `K` `J` `L`: pan up/down/left/right in viewer
- `1`~`9`: quick toggle corresponding tag (if exists)

---

## Data behavior / 数据行为说明

### Metadata file / 元数据文件

- Ratings, tags, tag colors, and scale settings are stored in `.image_picker.json`.
- Clearing cache removes `.image_picker.json` and thumbnail cache.

- 评分、标签、标签颜色与评分区间设置保存在 `.image_picker.json`。
- 清除缓存会删除 `.image_picker.json` 和缩略图缓存。

### Notes file / 备注文件

- Notes are auto-saved in `notes.txt`.
- Empty note entries are skipped during write.
- Clearing cache **does not remove** `notes.txt`.

- 备注自动写入 `notes.txt`。
- 空备注不会写入条目。
- 清除缓存**不会删除** `notes.txt`。


---

## Known limitations / 已知限制

- Tag-browser rendering for very large datasets may still depend on browser performance.
- The app is currently a single-file architecture (easy to distribute, harder to modularize/test).
- No built-in authentication (designed for local offline usage).

- 大规模图片集下，按标签浏览性能仍受浏览器渲染能力影响。
- 目前是单文件架构（分发方便，但模块化与测试不够细）。
- 未内置鉴权机制（默认面向本地离线使用）。


**感谢 Claude Code 和 Codex 在编写本工具时的大力支持**
