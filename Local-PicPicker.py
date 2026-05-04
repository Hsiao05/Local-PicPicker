#!/usr/bin/env python3
"""
Local-PicPicker
本地图片管理工具

用法:
    把本程序放到任意位置后运行:
        python image_picker.py
    启动时可选择图片文件夹；取消/不选择则读取程序所在文件夹。
    缓存和备注文字会保存在当前选择的图片文件夹里。

使用此工具时不要关闭命令行窗口！

依赖:
    pip install flask pillow
"""

import os
import sys
import json
import io
import shutil
import threading
import webbrowser
import socket
import signal
from pathlib import Path

try:
    from flask import Flask, jsonify, request, send_file, abort, Response
except ImportError:
    print("缺少依赖, 请运行: pip install flask pillow")
    sys.exit(1)

try:
    from PIL import Image
except ImportError:
    print("缺少依赖, 请运行: pip install flask pillow")
    sys.exit(1)


if getattr(sys, 'frozen', False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent


def choose_root_dir():
    """启动时选择图库文件夹；默认使用程序所在文件夹。"""
    default_dir = APP_DIR
    # 命令行传入文件夹时直接使用，方便高级用户或快捷方式指定目录。
    if len(sys.argv) > 1:
        arg_dir = Path(sys.argv[1]).expanduser().resolve()
        if arg_dir.exists() and arg_dir.is_dir():
            return arg_dir
        print(f"指定的文件夹无效，将使用程序所在文件夹: {arg_dir}")

    try:
        import tkinter as tk
        from tkinter import filedialog

        choice = {"mode": "app_dir"}
        root = tk.Tk()
        root.title("选择读取图片的路径")
        root.attributes('-topmost', True)
        root.resizable(False, False)

        frame = tk.Frame(root, padx=18, pady=16)
        frame.pack()
        tk.Label(frame, text="选择读取图片的路径", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        tk.Label(frame, text="请选择启动时要读取图片的目录：", pady=8).pack(anchor="w")

        btn_row = tk.Frame(frame, pady=8)
        btn_row.pack(fill="x")

        def choose_manual():
            selected = filedialog.askdirectory(
                title="选择包含图片的文件夹",
                initialdir=str(default_dir),
                parent=root,
            )
            if selected:
                choice["mode"] = "manual"
                choice["path"] = selected
                root.destroy()

        def choose_app_dir():
            choice["mode"] = "app_dir"
            root.destroy()

        tk.Button(btn_row, text="手动选择文件夹", width=18, command=choose_manual).pack(side="left", padx=(0, 10))
        tk.Button(btn_row, text="程序所在文件夹（Default）", width=20, command=choose_app_dir).pack(side="left")

        hint = f"当前默认目录：{default_dir}"
        tk.Label(frame, text=hint, fg="#666666", wraplength=420, justify="left").pack(anchor="w", pady=(6, 0))

        root.protocol("WM_DELETE_WINDOW", choose_app_dir)
        root.update_idletasks()
        w = root.winfo_width()
        h = root.winfo_height()
        x = (root.winfo_screenwidth() - w) // 2
        y = (root.winfo_screenheight() - h) // 2
        root.geometry(f"+{x}+{y}")
        root.mainloop()

        if choice.get("mode") == "manual" and choice.get("path"):
            return Path(choice["path"]).resolve()
    except Exception as e:
        print(f"无法打开文件夹选择窗口，将使用程序所在文件夹: {e}")
    return default_dir


ROOT = choose_root_dir()
META_FILE = ROOT / ".image_picker.json"
NOTES_FILE = ROOT / "notes.txt"
THUMB_DIR = ROOT / ".image_picker_thumbs"
THUMB_DIR.mkdir(exist_ok=True)

IMG_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}


def find_free_port(preferred=5000):
    candidates = [preferred] + list(range(preferred + 1, preferred + 30))
    for port in candidates:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            sock.close()
    raise RuntimeError("找不到可用端口，请关闭占用 127.0.0.1 端口的程序后重试。")


PORT = find_free_port()

app = Flask(__name__)
_lock = threading.Lock()


def load_meta():
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"items": {}, "tags": [], "tagColors": {}, "exported": {}, "settings": {"ratingMin": 0, "ratingMax": 1, "defaultRating": 0.5}}

def save_meta(meta):
    META_FILE.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_notes():
    if not NOTES_FILE.exists():
        return {}
    try:
        text = NOTES_FILE.read_text(encoding="utf-8")
    except Exception:
        return {}

    notes = {}
    # 新格式: 文件名\n备注内容\n\n (块与块之间空一行)
    # 兼容旧格式: 以 "\n---\n" 分隔
    parts = text.split("\n\n") if "\n\n" in text else text.split("\n---\n")
    for part in parts:
        block = part.strip("\n")
        if not block:
            continue
        lines = block.splitlines()
        if not lines:
            continue
        name = lines[0].strip()
        if not name:
            continue
        notes[name] = "\n".join(lines[1:]).strip("\n")
    return notes


def save_notes(notes):
    cleaned = {
        k: (v or "")
        for k, v in notes.items()
        if isinstance(k, str) and k.strip() and (v or "").strip()
    }
    if not cleaned:
        if NOTES_FILE.exists():
            NOTES_FILE.unlink()
        return

    chunks = []
    for name in sorted(cleaned.keys(), key=lambda x: x.lower()):
        # 按 [文件名(换行)(备注内容)] 记录, 条目间空一行
        chunks.append(f"{name}\n{cleaned[name].rstrip()}".rstrip())
    NOTES_FILE.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")


def list_images():
    """List images in ROOT (non-recursive)."""
    files = []
    for entry in sorted(os.listdir(ROOT)):
        p = ROOT / entry
        if not p.is_file():
            continue
        if p.suffix.lower() not in IMG_EXTS:
            continue
        if entry.startswith("."):
            continue
        files.append(entry)
    return files


@app.route("/")
def index():
    return Response(INDEX_HTML, mimetype="text/html; charset=utf-8")


@app.route("/api/images")
def api_images():
    meta = load_meta()
    files = list_images()
    notes = load_notes()
    items = []
    for i, name in enumerate(files):
        info = meta["items"].get(name, {})
        settings = meta.get("settings", {"ratingMin": 0, "ratingMax": 1, "defaultRating": 0.5})
        st = (ROOT / name).stat()
        items.append({
            "name": name,
            "index": i,
            "mtime": st.st_mtime,
            "size": st.st_size,
            "rating": info.get("rating", settings.get("defaultRating", 0.5)),
            "tags": info.get("tags", []),
            "note": notes.get(name, ""),
        })
    return jsonify({
        "items": items,
        "tags": meta.get("tags", []),
        "tagColors": meta.get("tagColors", {}),
        "settings": meta.get("settings", {"ratingMin": 0, "ratingMax": 1, "defaultRating": 0.5}),
        "root": str(ROOT),
    })


@app.route("/api/image/<path:name>")
def api_image(name):
    safe = Path(name).name
    p = ROOT / safe
    if not p.exists() or not p.is_file():
        abort(404)
    return send_file(str(p))


@app.route("/api/thumb/<path:name>")
def api_thumb(name):
    safe = Path(name).name
    p = ROOT / safe
    if not p.exists() or not p.is_file():
        abort(404)
    thumb_path = THUMB_DIR / (safe + ".jpg")
    if (not thumb_path.exists()) or thumb_path.stat().st_mtime < p.stat().st_mtime:
        try:
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((400, 400))
                im.save(thumb_path, "JPEG", quality=82)
        except Exception:
            return send_file(str(p))
    return send_file(str(thumb_path))


@app.route("/api/metadata", methods=["POST"])
def api_metadata():
    data = request.get_json(force=True)
    name = data.get("name")
    if not name:
        abort(400)
    with _lock:
        meta = load_meta()
        item = meta["items"].get(name, {"rating": 0, "tags": []})
        if "rating" in data:
            try:
                r = float(data["rating"])
                settings = meta.get("settings", {"ratingMin": 0, "ratingMax": 1})
                lo = float(settings.get("ratingMin", 0))
                hi = float(settings.get("ratingMax", 1))
                item["rating"] = max(lo, min(hi, r))
            except Exception:
                pass
        if "tags" in data:
            item["tags"] = list(dict.fromkeys(data["tags"]))
        meta["items"][name] = item
        save_meta(meta)
    return jsonify({"ok": True})


@app.route("/api/note", methods=["POST"])
def api_note():
    data = request.get_json(force=True)
    name = Path(data.get("name") or "").name
    note = str(data.get("note") or "")
    if not name:
        abort(400)
    with _lock:
        notes = load_notes()
        if note.strip():
            notes[name] = note
        else:
            notes.pop(name, None)
        save_notes(notes)
    return jsonify({"ok": True})


@app.route("/api/tags", methods=["POST"])
def api_tags():
    data = request.get_json(force=True)
    action = data.get("action")
    with _lock:
        meta = load_meta()
        tags = meta.get("tags", [])
        tag_colors = meta.setdefault("tagColors", {})
        if action == "add":
            t = (data.get("tag") or "").strip()
            if t == "已导出":
                abort(400)
            if t and t not in tags:
                tags.append(t)
            if t and data.get("color"):
                tag_colors[t] = data.get("color")
        elif action == "rename":
            old = data.get("old", "")
            new = (data.get("new") or "").strip()
            if old in tags and new and new not in tags and not (new == "已导出" and old != "已导出"):
                tags[tags.index(old)] = new
                if old in tag_colors:
                    tag_colors[new] = tag_colors.pop(old)
                if data.get("color"):
                    tag_colors[new] = data.get("color")
                for nm, info in meta["items"].items():
                    info["tags"] = [new if x == old else x for x in info.get("tags", [])]
        elif action == "color":
            t = data.get("tag")
            color = data.get("color")
            if t in tags and color:
                tag_colors[t] = color
        elif action == "delete":
            t = data.get("tag")
            if t in tags:
                tags.remove(t)
                tag_colors.pop(t, None)
                for nm, info in meta["items"].items():
                    info["tags"] = [x for x in info.get("tags", []) if x != t]
        meta["tags"] = tags
        save_meta(meta)
    return jsonify({"ok": True, "tags": meta["tags"], "tagColors": meta.get("tagColors", {})})


def _safe_tag_dir(tag):
    # sanitize tag to a folder name
    bad = '<>:"/\\|?*'
    name = "".join("_" if c in bad else c for c in tag).strip().rstrip(".")
    return name or "untagged"


@app.route("/api/settings", methods=["POST"])
def api_settings():
    data = request.get_json(force=True)
    with _lock:
        meta = load_meta()
        try:
            lo = float(data.get("ratingMin", 0))
            hi = float(data.get("ratingMax", 1))
            default = float(data.get("defaultRating", 0.5))
        except Exception:
            abort(400)
        if hi <= lo:
            abort(400)
        default = max(lo, min(hi, default))
        meta["settings"] = {"ratingMin": lo, "ratingMax": hi, "defaultRating": default}
        save_meta(meta)
    return jsonify({"ok": True, "settings": meta["settings"]})


@app.route("/api/reveal_folder", methods=["POST"])
def api_reveal_folder():
    import subprocess
    data = request.get_json(silent=True) or {}
    name = Path(data.get("name") or "").name
    target = ROOT
    try:
        if sys.platform.startswith("win"):
            if name:
                file_target = ROOT / name
                if file_target.exists() and file_target.is_file():
                    subprocess.Popen(["explorer", "/select,", str(file_target)])
                else:
                    subprocess.Popen(["explorer", str(target)])
            else:
                subprocess.Popen(["explorer", str(target)])
        elif sys.platform == "darwin":
            if name:
                file_target = ROOT / name
                if file_target.exists() and file_target.is_file():
                    subprocess.Popen(["open", "-R", str(file_target)])
                else:
                    subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/open_file", methods=["POST"])
def api_open_file():
    import subprocess
    data = request.get_json(force=True)
    name = Path(data.get("name") or "").name
    if not name:
        abort(400)
    target = ROOT / name
    if not target.exists() or not target.is_file():
        abort(404)
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/clear_cache_shutdown", methods=["POST"])
def api_clear_cache_shutdown():
    try:
        if META_FILE.exists():
            META_FILE.unlink()
        if THUMB_DIR.exists():
            shutil.rmtree(THUMB_DIR)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    def stop_server():
        import time
        time.sleep(0.35)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=stop_server, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/export", methods=["POST"])
def api_export():
    """Copy each tagged image into ROOT/<tag>/ and preserve all ratings/tags."""
    with _lock:
        meta = load_meta()
        exported = meta.setdefault("exported", {})
        copied = 0
        items = meta.setdefault("items", {})
        if "已导出" not in meta.get("tags", []):
            meta.setdefault("tags", []).append("已导出")
        meta.setdefault("tagColors", {}).setdefault("已导出", "#8ea0b8")
        for name, info in list(items.items()):
            tags = info.get("tags") or []
            if not tags:
                continue
            src = ROOT / name
            if not src.exists():
                continue
            did_export = False
            for tag in tags:
                if tag == "已导出":
                    continue
                folder = ROOT / _safe_tag_dir(tag)
                folder.mkdir(exist_ok=True)
                dst = folder / name
                if not dst.exists():
                    try:
                        shutil.copy2(src, dst)
                        copied += 1
                        did_export = True
                    except Exception as e:
                        print(f"copy failed {src} -> {dst}: {e}")
                exported.setdefault(tag, [])
                if name not in exported[tag]:
                    exported[tag].append(name)
            if did_export and "已导出" not in tags:
                info["tags"] = tags + ["已导出"]
                items[name] = info
        save_meta(meta)
    return jsonify({"ok": True, "copied": copied})


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Local-PicPicker</title>
<style>
  :root {
    --topbar-total-h: 156px;
    --bg: #191816;
    --paper: #1f1d1a;
    --surface: rgba(35, 33, 29, .78);
    --surface-strong: rgba(42, 39, 34, .92);
    --surface-soft: rgba(255,255,255,.035);
    --line: rgba(231,225,216,.13);
    --line-strong: rgba(231,225,216,.22);
    --text: #e8e1d7;
    --muted: #afa69b;
    --subtle: #7d7468;
    --accent: #e7d7b8;
    --accent-ink: #463b2f;
    --ok: #8b9b78;
    --danger: #a87263;
    --shadow: 0 22px 70px rgba(0,0,0,.36);
    --glass: blur(18px) saturate(1.05);
    --radius-xl: 28px;
    --radius-lg: 20px;
    --radius-md: 14px;
    --fast: 180ms cubic-bezier(.2,.8,.2,1);
    --slow: 360ms cubic-bezier(.16,1,.3,1);
  }
  body.light {
    --bg: #eee9e0;
    --paper: #f6f1e8;
    --surface: rgba(250,247,240,.72);
    --surface-strong: rgba(252,249,242,.92);
    --surface-soft: rgba(30,26,22,.045);
    --line: rgba(63,55,46,.14);
    --line-strong: rgba(63,55,46,.24);
    --text: #2f2a24;
    --muted: #6f665b;
    --subtle: #948a7e;
    --accent: #9b7b55;
    --accent-ink: #efe7db;
    --ok: #6f8060;
    --danger: #966758;
    --shadow: 0 24px 70px rgba(72,60,45,.16);
  }
  * { box-sizing: border-box; }
  html, body { margin:0; padding:0; height:100%; overflow:hidden; }
  body { background: var(--bg); color: var(--text); font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Inter", "SF Pro Display", "Segoe UI", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif; letter-spacing:.01em; transition: background var(--slow), color var(--slow); }
  button, input, select { font: inherit; }
  button { color: inherit; -webkit-tap-highlight-color: transparent; }
  #app { width:100vw; height:100vh; display:grid; grid-template-rows:auto 1fr; background: var(--bg); overflow:hidden; }

  #topbar { position:relative; z-index:20; margin:14px 18px 0; min-height:104px; display:grid; grid-template-rows:auto auto; gap:10px; align-items:center; padding:12px 14px; background: var(--surface); border:1px solid var(--line); border-radius:24px; backdrop-filter: var(--glass); box-shadow: var(--shadow); }
  .brand { display:grid; gap:2px; min-width:154px; }
  .brand strong { font-size:14px; font-weight:620; letter-spacing:.12em; }
  .brand span { font-size:11px; color:var(--subtle); letter-spacing:.16em; text-transform:uppercase; }
  #filename { min-width:120px; max-width:42vw; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; text-align:left; font-weight:520; color:var(--text); }
  #counter { color:var(--subtle); font-variant-numeric: tabular-nums; margin-left:8px; }
  .top-row, .bottom-row { display:grid; grid-template-columns:minmax(0, 1fr) auto; gap:14px; align-items:center; }
  .left-cluster, .right-cluster { display:flex; align-items:center; gap:10px; min-width:0; flex-wrap:wrap; }
  .right-cluster { justify-content:flex-end; }
  .top-actions { display:flex; align-items:center; justify-content:flex-end; gap:8px; flex-wrap:wrap; }
  .btn { border:1px solid var(--line); background: var(--surface-soft); border-radius:999px; min-height:38px; padding:0 14px; cursor:pointer; display:inline-flex; align-items:center; justify-content:center; gap:6px; transition: transform var(--fast), background var(--fast), border-color var(--fast), color var(--fast); }
  .btn:hover { transform: translateY(-1px); border-color: var(--line-strong); background: rgba(255,255,255,.07); }
  body.light .btn:hover { background: rgba(30,26,22,.07); }
  .btn:active { transform: translateY(0); }
  .btn.icon { width:38px; padding:0; }

  .mode-switch { justify-self:start; display:grid; grid-template-columns: repeat(3, 1fr); gap:4px; width:min(440px, 100%); padding:4px; background: var(--surface-soft); border:1px solid var(--line); border-radius:999px; position:relative; }
  .mode-switch button { position:relative; z-index:1; border:0; background:transparent; color:var(--muted); border-radius:999px; height:34px; cursor:pointer; transition: color var(--fast); }
  .mode-switch button.active { color:var(--text); }
  .mode-pill { position:absolute; top:4px; bottom:4px; left:4px; width:calc((100% - 8px) / 3); border-radius:999px; background: rgba(193,161,116,.22); border:1px solid rgba(193,161,116,.35); transition: transform var(--slow); }

  #workspace { position:relative; min-height:0; padding:14px 18px 18px; overflow:hidden; transition:padding-right var(--slow); }
  body.grid-mode.mark-open #workspace { padding-right: calc(var(--mark-dock-width, 360px) + 30px); }
  body.viewer-mode.mark-open #workspace { padding-right: calc(var(--mark-dock-width, 360px) + 30px); }
  body.tags-mode.mark-open #tag-view { padding-right: calc(var(--mark-dock-width, 360px) + 18px); }
  .view { display:none; width:100%; height:100%; }
  .view.active { display:block; }
  body.grid-mode #viewer-view:not(.active) { display:contents; }
  body.grid-mode #viewer-view:not(.active) #viewer-sidebar, body.grid-mode #viewer-view:not(.active) #viewer-resizer, body.grid-mode #viewer-view:not(.active) #viewer-canvas { display:none; }
  body.grid-mode #viewer-view:not(.active) #viewer-shell { display:contents; }
  body.grid-mode #mark-panel, body.tags-mode #mark-panel { position:fixed; right:18px; bottom:18px; top:var(--topbar-total-h); width:var(--mark-dock-width, 360px); height:auto; max-height:none; overflow:auto; z-index:25; }
  #grid-view { overflow:auto; padding:6px 4px 24px; scrollbar-width: thin; scrollbar-color: var(--line-strong) transparent; }
  #grid-wrap { display:grid; grid-template-columns: repeat(auto-fill, minmax(var(--grid-size, 180px), 1fr)); gap:16px; align-items:start; }
  .grid-card { position:relative; border:1px solid var(--line); border-radius:22px; min-height:calc(var(--grid-img-height, 180px) + 104px); background: var(--surface); backdrop-filter: var(--glass); padding:10px; cursor:pointer; transition: transform var(--fast), border-color var(--fast), background var(--fast); }

  .grid-card:hover { transform: translateY(-2px); border-color: var(--line-strong); background: var(--surface-strong); }
  .grid-card.selected { border-color: rgba(231,215,184,.95); box-shadow: 0 0 0 2px rgba(231,215,184,.35), inset 0 0 0 1px rgba(231,215,184,.28); background: rgba(231,215,184,.10); }
  body.light .grid-card.selected { border-color: rgba(155,123,85,.95); box-shadow: 0 0 0 3px rgba(155,123,85,.30), inset 0 0 0 1px rgba(155,123,85,.32); background: rgba(155,123,85,.12); }
  .select-badge { position:absolute; top:10px; right:10px; min-width:26px; height:26px; padding:0 7px; border-radius:999px; display:flex; align-items:center; justify-content:center; font-size:12px; font-weight:700; color:var(--accent-ink); background:var(--accent); box-shadow:0 6px 18px rgba(0,0,0,.22); }

  .grid-card img { width:100%; height:var(--grid-img-height, 180px); object-fit:contain; border-radius:16px; background: var(--paper); display:block; box-shadow: 0 12px 30px rgba(0,0,0,.18); }
  .grid-meta { display:grid; gap:7px; padding:10px 2px 2px; }
  .grid-name { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:13px; color:var(--text); }
  .grid-sub { display:flex; align-items:center; justify-content:space-between; gap:8px; color:var(--subtle); font-size:12px; }
  .mini-tags { display:flex; flex-wrap:wrap; gap:5px; min-height:22px; }
  .mini-tag { border:1px solid var(--line); border-radius:999px; padding:2px 7px; font-size:11px; color:var(--muted); background: var(--surface-soft); }

  #viewer-view { position:relative; overflow:hidden; border:1px solid var(--line); border-radius: var(--radius-xl); background: var(--paper); cursor:grab; box-shadow: inset 0 0 0 1px rgba(255,255,255,.02); }
  #viewer-view.grabbing { cursor:grabbing; }
  #viewer-view img { position:absolute; transform-origin:0 0; user-select:none; -webkit-user-select:none; -webkit-user-drag:none; pointer-events:none; border-radius:10px; box-shadow:0 28px 90px rgba(0,0,0,.42); transition: opacity var(--slow); }
  #empty { position:absolute; inset:0; display:flex; align-items:center; justify-content:center; color:var(--subtle); letter-spacing:.06em; pointer-events:none; }


  #viewer-shell { width:100%; height:100%; display:grid; grid-template-columns: var(--viewer-sidebar-width, 220px) 6px minmax(0, 1fr); gap:0; }
  #viewer-shell.mark-closed { }
  #viewer-sidebar { min-width:0; height:100%; overflow:hidden; border:1px solid var(--line); border-radius: var(--radius-xl) 0 0 var(--radius-xl); background: var(--surface); backdrop-filter: var(--glass); display:flex; flex-direction:column; }
  #viewer-side-head { padding:12px; border-bottom:1px solid var(--line); display:grid; gap:8px; }
  #viewer-side-head .field-label { display:flex; justify-content:space-between; align-items:center; }
  #viewer-resizer { cursor:col-resize; background: var(--surface-soft); border-top:1px solid var(--line); border-bottom:1px solid var(--line); transition: background var(--fast); }
  #viewer-resizer:hover { background: rgba(193,161,116,.16); }
  #viewer-thumbs { flex:1; min-height:0; overflow-y:auto; overflow-x:hidden; padding:10px; display:flex; flex-direction:column; align-items:center; gap:10px; scrollbar-width:thin; scrollbar-color:var(--line-strong) transparent; }
  .viewer-thumb { width:min(var(--viewer-thumb-size, 118px), calc(100% - 4px)); flex:0 0 auto; border:1px solid var(--line); border-radius:16px; background: var(--surface-soft); padding:7px; cursor:pointer; overflow:hidden; transition: transform var(--fast), border-color var(--fast), background var(--fast); }
  .viewer-thumb:hover { transform:translateY(-1px); border-color:var(--line-strong); }
  .viewer-thumb.active { border-color: rgba(231,215,184,.95); background: rgba(231,215,184,.16); box-shadow: 0 0 0 1px rgba(231,215,184,.35); }
  body.light .viewer-thumb.active { border-color: rgba(155,123,85,.95); background: rgba(155,123,85,.14); box-shadow: 0 0 0 2px rgba(155,123,85,.30); }
  body.light .tag-card.active { border-color: rgba(155,123,85,.95); box-shadow: 0 0 0 3px rgba(155,123,85,.26); background: rgba(155,123,85,.12); }
  .viewer-thumb > img { width:100% !important; height:calc(var(--viewer-thumb-size, 118px) * .72) !important; aspect-ratio:auto; object-fit:contain; border-radius:11px; display:block; pointer-events:none; -webkit-user-drag:none; position:static !important; transform:none !important; box-shadow:none !important; opacity:1 !important; }
  .viewer-thumb-name { margin-top:6px; color:var(--muted); font-size:11px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  #viewer-canvas { position:relative; min-width:0; overflow:hidden; border:1px solid var(--line); border-left:0; border-right:0; border-radius:0; background: var(--paper); cursor:grab; box-shadow: inset 0 0 0 1px rgba(255,255,255,.02); }
  #viewer-canvas.grabbing { cursor:grabbing; }
  #viewer-canvas > img { position:absolute; transform-origin:0 0; user-select:none; -webkit-user-select:none; -webkit-user-drag:none; pointer-events:none; border-radius:0; box-shadow:0 28px 90px rgba(0,0,0,.42); transition: opacity 120ms ease-out; will-change: transform; }

  #tag-view { overflow:auto; padding:4px 2px 28px; transition: padding-right var(--slow); }
  
  .tag-section { border:1px solid var(--line); border-radius:24px; background: var(--surface); backdrop-filter: var(--glass); margin-bottom:16px; overflow:hidden; }
  .tag-section-head { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:14px 16px; border-bottom:1px solid var(--line); }
  .tag-section-title { display:flex; align-items:center; gap:10px; font-weight:560; }
  .tag-dot { width:12px; height:12px; border-radius:50%; background: var(--accent); border:1px solid var(--line-strong); }
  .tag-section-actions { display:flex; align-items:center; gap:8px; color:var(--subtle); font-size:12px; }
  .tag-strip { display:flex; gap:12px; overflow-x:auto; padding:14px 16px; scrollbar-width: thin; scrollbar-color: var(--line-strong) transparent; align-items:stretch; }
  .tag-section.expanded .tag-strip { display:grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); overflow:visible; }
  .tag-card { position:relative; min-width:170px; max-width:170px; display:flex; flex-direction:column; gap:8px; overflow:hidden; border:1px solid var(--line); background: var(--surface-soft); border-radius:18px; padding:8px; cursor:pointer; transition: border-color var(--fast), box-shadow var(--fast), background var(--fast); }
  .tag-section.expanded .tag-card { max-width:none; }
  .tag-card img { width:100%; height:128px; object-fit:contain; display:block; flex:0 0 auto; border-radius:12px; background:var(--paper); box-shadow: 0 12px 30px rgba(0,0,0,.16); }

  .tag-card.selected { border-color: rgba(231,215,184,.95); box-shadow: 0 0 0 2px rgba(231,215,184,.28); background: rgba(231,215,184,.10); }
  .tag-card .select-badge { top:12px; right:12px; }

  .tag-card-name { font-size:12px; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; margin:7px 0; }
  .untag-btn { width:100%; min-height:28px; border-radius:999px; border:1px solid var(--line); background: transparent; color:var(--danger); cursor:pointer; }

  #mark-panel, #help-panel { position:absolute; z-index:25; width:min(440px, calc(100vw - 44px)); background: var(--surface); border:1px solid var(--line); border-radius:26px; box-shadow:var(--shadow); backdrop-filter:var(--glass); transition: opacity 120ms ease-out; }
  #mark-panel { right:22px; bottom:22px; padding:18px; display:flex; flex-direction:column; gap:16px; }
  body.viewer-mode #mark-panel { position:fixed; right:18px; bottom:18px; top:var(--topbar-total-h); width:var(--mark-dock-width, 360px); height:auto; max-height:none; border-radius:26px; box-shadow:var(--shadow); overflow:auto; opacity:1; transform:none; background: var(--surface); border:1px solid var(--line); backdrop-filter: var(--glass); -webkit-backdrop-filter: var(--glass); }


  body.viewer-mode #mark-panel.hidden { display:none; }
  body.mark-open #panel-toggle { display:none !important; }
  body.mark-closed #panel-toggle { display:inline-flex !important; }
  #help-panel { left:22px; bottom:22px; padding:16px; opacity:1; transform:translateY(0) scale(1); transition: opacity 120ms ease-out; }
  #mark-panel.hidden { display:none; }
  #help-panel.hidden { opacity:0; transform:translateY(12px) scale(.985); pointer-events:none; }
  .panel-head { display:flex; align-items:center; justify-content:space-between; gap:12px; }
  .panel-title { display:grid; gap:2px; }
  .panel-title strong { font-size:15px; font-weight:600; letter-spacing:.04em; }
  .panel-title span { font-size:11px; color:var(--subtle); text-transform:uppercase; letter-spacing:.14em; }
  .section-card { background: rgba(255,255,255,.045); border:1px solid var(--line); border-radius:20px; padding:14px; }
  body.light .section-card { background: rgba(30,26,22,.04); }
  .rating-top { display:flex; justify-content:space-between; align-items:baseline; margin-bottom:12px; }
  .field-label { font-size:12px; color:var(--muted); letter-spacing:.13em; text-transform:uppercase; }
  #rating-val { font-size:32px; line-height:1; color:var(--accent); font-weight:520; font-variant-numeric:tabular-nums; letter-spacing:-.045em; }
  input[type="range"] { appearance:none; width:100%; height:32px; background:transparent; cursor:pointer; }
  input[type="range"]::-webkit-slider-runnable-track { height:5px; border-radius:999px; background: var(--line-strong); }
  input[type="range"]::-webkit-slider-thumb { appearance:none; width:24px; height:24px; margin-top:-9.5px; border-radius:50%; background:var(--accent); border:5px solid var(--surface-strong); box-shadow:0 3px 14px rgba(0,0,0,.24); transition: transform var(--fast); }
  input[type="range"]:hover::-webkit-slider-thumb { transform:scale(1.08); }
  input[type="range"]::-moz-range-track { height:5px; border-radius:999px; background:var(--line-strong); }
  input[type="range"]::-moz-range-thumb { width:16px; height:16px; border-radius:50%; background:var(--accent); border:5px solid var(--surface-strong); }
  .tag-toolbar { display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; }
  .tag-hint { color:var(--subtle); font-size:12px; }
  #tag-list { display:flex; flex-wrap:wrap; gap:9px; max-height:210px; overflow:auto; }
  .tag-chip { min-height:40px; display:inline-flex; align-items:center; gap:8px; border:1px solid var(--line); border-radius:999px; background: var(--surface-soft); color:var(--muted); padding:0 14px; cursor:pointer; transition: transform var(--fast), background var(--fast), color var(--fast), border-color var(--fast); }
  .tag-chip:hover { transform:translateY(-1px); color:var(--text); border-color:var(--line-strong); }
  .tag-chip.selected { color:var(--text); border-color: rgba(193,161,116,.48); background: rgba(193,161,116,.16); }
  .tag-chip .dot { width:8px; height:8px; border-radius:50%; background:var(--accent); border:1px solid var(--line-strong); }
  .tag-empty { color:var(--subtle); font-size:13px; padding:6px 2px; }
  #new-tag-row { display:grid; grid-template-columns:minmax(0, 1fr) 44px; gap:8px; margin-top:12px; align-items:center; }
  #new-tag { min-width:0; width:100%; }
  #add-tag-btn { width:44px; min-width:44px; padding:0; }
  input[type="text"], input:not([type]) { background: var(--surface-soft); border:1px solid var(--line); color:var(--text); border-radius:14px; padding:11px 12px; outline:none; transition:border-color var(--fast), background var(--fast); }
  input:focus { border-color: rgba(193,161,116,.45); }
  #export-btn { width:100%; min-height:44px; background: rgba(139,155,120,.16); border-color: rgba(139,155,120,.34); color:var(--text); font-weight:560; }
  #note-wrap { display:grid; gap:8px; margin-top:10px; }
  #note-editor { width:100%; min-height:108px; resize:vertical; background: var(--surface-soft); border:1px solid var(--line); color:var(--text); border-radius:14px; padding:10px 12px; outline:none; line-height:1.45; }
  .bottom-actions { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:8px; margin-top:14px; }
  .bottom-actions .btn { width:100%; white-space:nowrap; }

  .kbd { display:inline-flex; align-items:center; justify-content:center; min-width:25px; height:22px; padding:0 7px; margin:0 2px; border:1px solid var(--line); border-radius:7px; background:var(--surface-soft); color:var(--text); font-size:12px; font-variant-numeric:tabular-nums; }
  .floating-toggle { position:absolute; z-index:24; min-height:46px; border-radius:999px; border:1px solid var(--line); background: var(--surface); backdrop-filter:var(--glass); box-shadow:var(--shadow); padding:0 16px; cursor:pointer; color:var(--text); display:none; align-items:center; gap:8px; transition: transform var(--fast), border-color var(--fast); }
  .floating-toggle:hover { transform:translateY(-2px); border-color:var(--line-strong); }
  #panel-toggle { position:static; display:inline-flex; }
  #help-toggle { left:22px; bottom:22px; }
  #help-panel.hidden + #help-toggle { display:flex; }

  #settings-dialog, #tag-manager { position:fixed; inset:0; z-index:60; display:none; align-items:center; justify-content:center; background:rgba(0,0,0,.38); backdrop-filter: blur(10px); }

  body.light #settings-dialog, body.light #tag-manager { background:rgba(65,55,43,.18); }
  body.light.viewer-mode #mark-panel { background: rgba(252,249,242,.63); border-left:1px solid rgba(63,55,46,.15); backdrop-filter: blur(23px); -webkit-backdrop-filter: blur(23px); }
  #settings-dialog.open, #tag-manager.open { display:flex; }
  .dialog { width:min(760px, calc(100vw - 42px)); max-height:min(760px, calc(100vh - 42px)); overflow:hidden; background:var(--surface-strong); border:1px solid var(--line); border-radius:30px; box-shadow:var(--shadow); backdrop-filter:var(--glass); display:grid; grid-template-rows:auto 1fr auto; }
  .dialog-head, .dialog-foot { padding:18px 20px; display:flex; align-items:center; justify-content:space-between; gap:12px; border-bottom:1px solid var(--line); }
  .dialog-foot { border-bottom:0; border-top:1px solid var(--line); justify-content:flex-end; }
  #manager-list { overflow:auto; padding:12px 20px; display:grid; gap:10px; }
  .manager-row { display:grid; grid-template-columns: 1fr 120px auto auto; gap:10px; align-items:center; border:1px solid var(--line); border-radius:18px; padding:10px; background:var(--surface-soft); }
  .color-select { width:100%; border:1px solid var(--line); border-radius:12px; background:var(--surface-soft); color:var(--text); padding:9px; }
  .small-dialog { width:min(460px, calc(100vw - 42px)); }
  .settings-body { padding:18px 20px; display:grid; gap:12px; }
  .settings-body label { display:grid; gap:6px; color:var(--muted); font-size:13px; }
  .settings-body input { width:100%; }


  .context-controls { display:flex; align-items:center; gap:10px; min-width:0; }
  .context-control { display:none; align-items:center; gap:8px; padding:0 10px; min-height:38px; border:1px solid var(--line); border-radius:999px; background:var(--surface-soft); color:var(--muted); white-space:nowrap; }
  .context-control.active { display:flex; }

  .context-control label { font-size:11px; letter-spacing:.12em; text-transform:uppercase; color:var(--subtle); }
  .seg-slider { display:grid; grid-template-columns:repeat(var(--segments, 4), 1fr); gap:3px; padding:3px; border-radius:999px; border:1px solid var(--line); background:var(--surface-soft); position:relative; min-width:260px; }
  .seg-slider button { position:relative; z-index:1; border:0; background:transparent; border-radius:999px; color:var(--muted); height:28px; cursor:pointer; transition:color var(--fast); font-size:12px; }
  .seg-slider button.active { color:var(--text); }
  .seg-pill { position:absolute; top:3px; bottom:3px; left:3px; width:calc((100% - 6px) / var(--segments, 4)); border-radius:999px; background:rgba(193,161,116,.18); border:1px solid rgba(193,161,116,.32); transition:transform var(--slow); }

  @media (max-width: 900px) {
    #topbar { grid-template-columns:1fr; align-items:stretch; }
    .brand { display:none; }
    #filename { text-align:left; }
    #mark-panel, #help-panel { width:calc(100vw - 32px); left:16px; right:16px; }
    #help-panel { bottom:90px; }
    .manager-row { grid-template-columns:1fr; }
  }
</style>
</head>
<body>
<div id="app">
  <header id="topbar">
    <div class="top-row">
      <div class="left-cluster">
        <button class="btn" id="help-toggle" title="显示或隐藏操作提示">💡提示</button>
        <div class="mode-switch" aria-label="视图模式"><div class="mode-pill" id="mode-pill"></div><button data-mode="grid" class="active">总览(S)</button><button data-mode="viewer">大图(D)</button><button data-mode="tags">按标签(F)</button></div>
        <div class="context-control active" id="sort-control"><label>排序</label><div class="seg-slider" id="sort-slider" style="--segments:5"><div class="seg-pill" id="sort-pill"></div><button data-sort="index" class="active">默认</button><button data-sort="name">文件名</button><button data-sort="mtime">修改时间</button><button data-sort="rating">评分</button><button data-sort="type">类型</button></div><button class="btn icon" id="sort-dir-btn" title="切换正倒序">↑</button></div>
        <div class="context-control active" id="grid-size-control"><label>大小</label><input type="range" id="grid-size-range" min="120" max="320" value="180"></div>
      </div>
      <div class="right-cluster">
        <button class="btn icon" id="theme-btn" title="切换浅色/深色">☼</button>
        <button class="btn" id="hide-exported-btn" title="在缩略图/大图中隐藏已导出图片">隐藏已导出: 关</button><button class="btn icon" id="refresh-btn" title="从本地刷新图库">↻</button>
        <button class="btn icon" id="settings-btn" title="评分设置">⚙</button>
        <button class="btn" id="clear-close-btn" title="清除缓存并关闭">清除缓存并关闭</button>
      </div>
    </div>
    <div class="bottom-row">
      <div class="left-cluster">
        <span id="counter">0 / 0</span>
        <button class="btn icon" id="prev-btn" title="上一张">←</button><button class="btn icon" id="next-btn" title="下一张">→</button>
        <span id="filename">—</span>
      </div>
      <div class="right-cluster"><span id="file-meta" style="font-size:12px;color:var(--muted);">分辨率 -- × -- · 大小 -- · 修改时间 --</span><button class="btn icon" id="fit-btn" title="适配缩放 (E)">↕</button><button class="btn icon" id="full-btn" title="全屏 (W)">⛶</button><button class="btn" id="panel-toggle" title="打开标记面板">打开标记面板</button></div>
    </div>
  </header>

  <main id="workspace">
    <section id="grid-view" class="view active"><div id="grid-wrap"></div></section>
    <section id="viewer-view" class="view"><div id="viewer-shell"><aside id="viewer-sidebar"><div id="viewer-side-head"><label class="field-label">缩略图 <span>size</span></label><input type="range" id="viewer-thumb-size" min="70" max="220" value="118"></div><div id="viewer-thumbs"></div></aside><div id="viewer-resizer"></div><div id="viewer-canvas"><img id="img" draggable="false" style="display:none"><div id="empty">将图片放入脚本所在文件夹后刷新页面</div></div></div></section>
    <section id="tag-view" class="view"></section>
  </main>

  <section id="mark-panel"><div class="panel-head"><div class="panel-title"><strong>筛选标记</strong><span>tag & rating</span></div><button class="btn icon" id="hide-panel" title="收起">×</button></div><div class="section-card"><div class="rating-top"><label class="field-label" for="rating">评分</label><span id="rating-val">0.000</span></div><input type="range" id="rating" min="0" max="1" step="0.001" value="0"></div><div class="section-card"><div class="tag-toolbar"><label class="field-label">标签</label><span class="tag-hint">点击标签即可选择</span></div><div id="tag-list"></div><div id="new-tag-row"><input id="new-tag" placeholder="新建标签，按 Enter 确认"><button class="btn icon" id="add-tag-btn" title="添加标签">＋</button></div></div><button class="btn" id="manager-btn">标签管理器</button><div style="margin-top:10px;"><button class="btn" id="export-btn" style="width:100%;min-height:52px;font-size:15px;font-weight:600;">按标签导出到子文件夹</button></div><div class="section-card" id="note-wrap"><div class="tag-toolbar"><label class="field-label" for="note-editor">备注文字</label><span class="tag-hint">自动保存到 notes.txt</span></div><textarea id="note-editor" placeholder="输入当前图片备注，自动保存"></textarea></div><div style="flex:1;"></div><div class="bottom-actions"><button class="btn" id="reveal-folder-btn">在本地文件夹显示</button><button class="btn" id="open-file-btn">默认方式打开</button></div></section>


  <section id="help-panel">
    <div class="panel-head"><div class="panel-title"><strong>操作提示</strong><span>quick guide</span></div><button class="btn icon" id="hide-help" title="收起">×</button></div>
    <div class="help-list">
      <div><span class="kbd">S</span><span class="kbd">D</span><span class="kbd">F</span> 快速切换视图；<span class="kbd">Space</span> 在缩略图总览/按标签浏览/大图间切换。</div>
      <div>启动时可手动选择图片文件夹；如取消选择，则读取程序所在文件夹。缓存文件保存在当前图片文件夹，清除缓存不会删除 notes.txt。多开时每个窗口会自动使用不同本地端口。</div>
      <div>“在本地文件夹显示”会尽量直接定位并选中当前图片；在部分 Linux 文件管理器中若不支持选中文件，则会退化为仅打开所在文件夹。</div>
      <div><span class="kbd">←</span><span class="kbd">→</span><span class="kbd">↑</span><span class="kbd">↓</span><span class="kbd">PageUp</span><span class="kbd">PageDown</span> 切换图片；<span class="kbd">W</span> 全屏；<span class="kbd">E</span> 适配；<span class="kbd">-</span><span class="kbd">=</span> 缩放。</div>
      <div>缩略图模式：单击选中，双击进入大图，支持排序、大小滑块、隐藏已导出。</div>
      <div>大图模式：左栏缩略图可调宽/大小，滚轮缩放、按住左键平移、双击回到缩略图；切换图片时不做分辨率缩放过渡动画；<span class="kbd">I</span><span class="kbd">K</span><span class="kbd">J</span><span class="kbd">L</span> 可上/下/左/右平移。</div>
      <div>缩略图/按标签浏览：按住 <span class="kbd">Ctrl</span>（Mac <span class="kbd">⌘</span>）可多选，按住 <span class="kbd">Shift</span> 可范围选择。多选后可批量设置评分、标签，并把备注追加到所选图片末尾。</div>

    </div>
  </section>
  

  <div id="settings-dialog">
    <div class="dialog small-dialog">
      <div class="dialog-head"><div class="panel-title"><strong>评分设置</strong><span>rating scale</span></div><button class="btn icon" id="close-settings">×</button></div>
      <div class="settings-body"><label>最小值<input type="number" id="rating-min-input" step="0.1" value="0"></label><label>最大值<input type="number" id="rating-max-input" step="0.1" value="1"></label><label>默认评分<input type="number" id="rating-default-input" step="0.1" value="0.5"></label></div>
      <div class="dialog-foot"><button class="btn" id="save-settings">保存</button></div>
    </div>
  </div>

  <div id="tag-manager">
    <div class="dialog">
      <div class="dialog-head"><div class="panel-title"><strong>标签管理器</strong><span>rename · color · delete</span></div><button class="btn icon" id="close-manager">×</button></div>
      <div id="manager-list"></div>
      <div class="dialog-foot"><button class="btn" id="done-manager">完成</button></div>
    </div>
  </div>
</div>

<script>
const palette = { sand:'#c1a174', moss:'#8b9b78', clay:'#a87263', ink:'#8f8b82', tea:'#9a8a65', smoke:'#7f8a86', bark:'#8b745f' };
const state = { items: [], tags: [], tagColors: {}, settings: {ratingMin:0, ratingMax:1, defaultRating:0.5}, order: [], current: -1, mode: 'grid', zoom: 1, tx: 0, ty: 0, natW: 0, natH: 0, fit: true, gridSize: 180, sortKey: 'index', sortAsc: true, hideExported: false, light: false, noteSaving: false, noteHydrating: false, selected: [], selectionAnchor: null, batchNoteBase: {} };
const el = id => document.getElementById(id);
const viewer = el('viewer-canvas'), img = el('img');
function updateTopbarOffset(){
  const topbar = el('topbar');
  if(!topbar) return;
  const rect = topbar.getBoundingClientRect();
  const top = Math.ceil(rect.bottom + 10);
  document.documentElement.style.setProperty('--topbar-total-h', `${top}px`);
}
async function api(url, opts={}) { const r = await fetch(url, opts); return await r.json(); }
async function loadAll() { const data = await api('/api/images'); state.items = data.items; state.tags = data.tags; state.tagColors = data.tagColors || {}; state.settings = data.settings || {ratingMin:0, ratingMax:1, defaultRating:0.5}; configureRatingScale(); applySort(); const vis=getVisibleOrder(); const prevSelected = state.selected.filter(i => state.items[i]); state.selected = prevSelected.filter(i => vis.includes(i) || state.mode === 'tags'); if (!vis.length) state.current = -1; else if (state.selected.length) state.current = state.order.indexOf(state.selected[state.selected.length - 1]); else if (state.current < 0 || !vis.includes(state.order[state.current])) state.current = state.order.indexOf(vis[0]); renderAll(); updateCurrentUI(); }
function selectedItems(){ return state.selected.map(i => state.items[i]).filter(Boolean); }
function curItem(){ return state.current >= 0 ? state.items[state.order[state.current]] : null; }
function isMultiSelecting(){ return state.selected.length > 1; }
function clearSelection(keepCurrent=false){
  state.selected = [];
  state.selectionAnchor = null;
  state.batchNoteBase = {};
  if(!keepCurrent) state.current = -1;
}
function setSingleSelection(itemIdx){
  state.selected = itemIdx >= 0 ? [itemIdx] : [];
  state.selectionAnchor = itemIdx >= 0 ? itemIdx : null;
  state.batchNoteBase = {};
  state.current = itemIdx >= 0 ? state.order.indexOf(itemIdx) : -1;
}
function recordBatchNoteBase(){
  state.batchNoteBase = {};
  for(const idx of state.selected){
    const it = state.items[idx];
    if(it) state.batchNoteBase[idx] = it.note || '';
  }
}
function buildTagIntersection(items){
  if(!items.length) return [];
  let common = new Set(items[0].tags || []);
  for(const it of items.slice(1)){
    const tags = new Set(it.tags || []);
    common = new Set([...common].filter(tag => tags.has(tag)));
  }
  return [...common];
}
function updateSelection(itemIdx, event, source='grid'){
  const vis = source === 'tags' ? state.items.map((_, i) => i).filter(i => isVisibleItem(state.items[i])) : getVisibleOrder();
  const ctrlLike = !!(event && (event.ctrlKey || event.metaKey));
  const shiftLike = !!(event && event.shiftKey);
  const existingPos = state.selected.indexOf(itemIdx);
  if(shiftLike && state.selectionAnchor !== null && vis.includes(state.selectionAnchor)){
    const a = vis.indexOf(state.selectionAnchor);
    const b = vis.indexOf(itemIdx);
    const [start, end] = a <= b ? [a, b] : [b, a];
    state.selected = vis.slice(start, end + 1);
  } else if(ctrlLike){
    if(existingPos >= 0) state.selected.splice(existingPos, 1);
    else state.selected.push(itemIdx);
    state.selectionAnchor = itemIdx;
  } else {
    setSingleSelection(itemIdx);
    return;
  }
  state.selected = Array.from(new Set(state.selected));
  if(!state.selected.length) state.current = -1;
  else state.current = state.order.indexOf(state.selected[state.selected.length - 1]);
  recordBatchNoteBase();
}

function tagColor(tag) { return state.tagColors[tag] || palette.sand; }
function isVisibleItem(item){ return !(state.hideExported && Array.isArray(item.tags) && item.tags.includes('已导出')); }
function applySort() { state.order = state.items.map((_, i) => i); const dir = state.sortAsc ? 1 : -1; state.order.sort((a,b)=>{ const A=state.items[a], B=state.items[b]; if(state.sortKey==='name') return A.name.localeCompare(B.name, 'zh-Hans-CN', {numeric:true}) * dir; if(state.sortKey==='mtime') return ((A.mtime||0)-(B.mtime||0))*dir; if(state.sortKey==='rating') return ((A.rating||0)-(B.rating||0))*dir;
      if(state.sortKey==='type'){ const extA=(A.name.split('.').pop()||'').toLowerCase(); const extB=(B.name.split('.').pop()||'').toLowerCase(); const c=extA.localeCompare(extB,'zh-Hans-CN',{numeric:true}); if(c!==0) return c*dir; return A.name.localeCompare(B.name,'zh-Hans-CN',{numeric:true})*dir; } return ((A.index||0)-(B.index||0))*dir; }); }
function renderAll() { renderGrid(); renderViewerThumbs(); renderTags(); renderTagBrowser(); renderManager(); updateCounter(); }
function updateCounter() { const vis = getVisibleOrder(); if(isMultiSelecting()){ el('counter').textContent = `已选择 ${state.selected.length} 张 / 共 ${vis.length} 张`; return; } const cur = curItem(); const curPos = cur ? vis.indexOf(state.items.indexOf(cur)) : -1; el('counter').textContent = (curPos >= 0 ? curPos + 1 : 0) + ' / ' + vis.length; }
function configureRatingScale() { const r=el('rating'); const st=state.settings; r.min=st.ratingMin; r.max=st.ratingMax; r.step=(Math.abs(st.ratingMax-st.ratingMin)/1000)||0.001; el('rating-min-input').value=st.ratingMin; el('rating-max-input').value=st.ratingMax; el('rating-default-input').value=st.defaultRating; }
function setMarkOpenState(open) {
  document.body.classList.toggle('mark-open', open);
  document.body.classList.toggle('mark-closed', !open);
  const shell = el('viewer-shell');
  if (shell) shell.classList.toggle('mark-closed', !open);
}
function schedulePanelRelayout() {
  updateTopbarOffset();
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(state.mode==='tags') renderTagBrowser();
    renderGrid();
  }));
  if (state.mode==='viewer' && state.fit) {
    setTimeout(()=>{ if(state.mode==='viewer' && state.fit) fitToView(); }, 220);
    setTimeout(()=>{ if(state.mode==='viewer' && state.fit) fitToView(); }, 380);
  }
}
function openMarkPanel() {
  el('mark-panel').classList.remove('hidden');
  setMarkOpenState(true);
  schedulePanelRelayout();
}
function closeMarkPanel() {
  el('mark-panel').classList.add('hidden');
  setMarkOpenState(false);
  schedulePanelRelayout();
}
function setMode(mode) { state.mode = mode; document.body.classList.toggle('viewer-mode', mode === 'viewer'); document.body.classList.toggle('grid-mode', mode === 'grid'); document.body.classList.toggle('tags-mode', mode === 'tags'); if (mode === 'viewer') { openMarkPanel(); } else { setMarkOpenState(!el('mark-panel').classList.contains('hidden')); } document.querySelectorAll('.view').forEach(v => v.classList.remove('active')); el(mode === 'grid' ? 'grid-view' : mode === 'viewer' ? 'viewer-view' : 'tag-view').classList.add('active'); document.querySelectorAll('.mode-switch button').forEach((b,i) => { const a = b.dataset.mode === mode; b.classList.toggle('active', a); if(a) el('mode-pill').style.transform = `translateX(${i * 100}%)`; }); document.querySelectorAll('.context-control').forEach(c=>c.classList.remove('active')); if(mode==='grid'){ el('grid-size-control').classList.add('active'); el('sort-control').classList.add('active'); } if(mode==='viewer'){ el('sort-control').classList.add('active'); const vis=getVisibleOrder(); const cur=state.current>=0?state.order[state.current]:-1; if(vis.length && !vis.includes(cur)) state.current = state.order.indexOf(vis[0]); ensureImageLoaded(); setTimeout(()=>{ if(state.fit) fitToView(); }, 380); } if (mode==='tags') { renderTagBrowser(); } else { el('tag-manager').classList.remove('open'); document.body.classList.remove('tag-manager-open'); } updateTopbarOffset(); requestAnimationFrame(updateTopbarOffset); setTimeout(updateTopbarOffset, 120); setTimeout(updateTopbarOffset, 320); }
document.querySelectorAll('.mode-switch button').forEach(b => b.onclick = () => setMode(b.dataset.mode));
function getVisibleOrder(){ return state.order.filter(i => isVisibleItem(state.items[i])); }
function renderGrid() { const wrap = el('grid-wrap'); wrap.style.setProperty('--grid-size', state.gridSize + 'px'); wrap.innerHTML = ''; const vis = getVisibleOrder(); const showBadge = isMultiSelecting(); vis.forEach((itemIdx, pos) => { const it = state.items[itemIdx]; const selectOrder = state.selected.indexOf(itemIdx); const card = document.createElement('div'); card.className = 'grid-card' + (selectOrder >= 0 ? ' selected' : ''); card.ondblclick = () => { setSingleSelection(itemIdx); setMode('viewer'); }; card.onclick = (ev) => { updateSelection(itemIdx, ev, 'grid'); updateCurrentUI(); renderAll(); if(!ev.shiftKey && !(ev.ctrlKey || ev.metaKey)) return; }; card.innerHTML = `<img src="/api/thumb/${encodeURIComponent(it.name)}" loading="lazy">${(showBadge && selectOrder >= 0) ? `<div class="select-badge">${selectOrder + 1}</div>` : ''}<div class="grid-meta"><div class="grid-name" title="${it.name}">${it.name}</div><div class="grid-sub"><span>评分 ${Number(it.rating || 0).toFixed(3)}</span><span>${pos+1}</span></div><div class="mini-tags">${it.tags.map(t=>`<span class="mini-tag" style="border-color:${tagColor(t)}55">${t}</span>`).join('')}</div></div>`; wrap.appendChild(card); }); }
function selectByOrderIndex(pos, loadViewer=true) { const vis = getVisibleOrder(); if (pos < 0 || pos >= vis.length) return; const targetIdx = vis[pos]; setSingleSelection(targetIdx); updateCurrentUI(); renderGridSelection(); renderViewerThumbSelection(); if (loadViewer && state.mode === 'viewer') ensureImageLoaded(); }
function renderGridSelection() { document.querySelectorAll('.grid-card').forEach((d,i)=>{ const vis=getVisibleOrder(); const itemIdx = vis[i]; d.classList.toggle('selected', state.selected.includes(itemIdx)); }); }
function renderViewerThumbs() { const box = el('viewer-thumbs'); if (!box) return; box.innerHTML = ''; const vis = getVisibleOrder(); vis.forEach((itemIdx, pos) => { const it = state.items[itemIdx]; const d = document.createElement('div'); d.className = 'viewer-thumb' + (pos === state.current ? ' active' : ''); d.innerHTML = `<img src="/api/thumb/${encodeURIComponent(it.name)}" loading="lazy" draggable="false"><div class="viewer-thumb-name" title="${it.name}">${it.name}</div>`; d.onclick = () => selectByOrderIndex(pos); box.appendChild(d); }); }
function renderViewerThumbSelection() { const vis = getVisibleOrder(); const cur = state.current >=0 ? state.order[state.current] : -1; const pos = vis.indexOf(cur); document.querySelectorAll('.viewer-thumb').forEach((d,i)=>d.classList.toggle('active', i === pos)); const a = document.querySelector('.viewer-thumb.active'); if (a && state.mode === 'viewer') a.scrollIntoView({block:'nearest'}); }
function formatBytes(n){ if(!Number.isFinite(n)) return '--'; const u=['B','KB','MB','GB']; let i=0; while(n>=1024&&i<u.length-1){n/=1024;i++;} return (i===0?Math.round(n):n.toFixed(1))+' '+u[i]; }
function formatTime(ts){ if(!ts) return '--'; const d=new Date(ts*1000); return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')+' '+String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0'); }
function updateCurrentUI() {
  const multi = isMultiSelecting();
  const items = selectedItems();
  const it = curItem();
  if(multi){
    el('filename').textContent = `已选择 ${items.length} 张图片`;
    el('file-meta').textContent = '批量编辑模式 · 可统一设置评分、标签，并将备注追加到所选图片';
    const ratings = [...new Set(items.map(x => Number(x.rating || 0).toFixed(3)))];
    el('rating').value = items.length ? (items[items.length - 1].rating || 0) : 0;
    el('rating-val').textContent = ratings.length === 1 ? ratings[0] : '批量';
    const noteBox = el('note-editor');
    if(noteBox){
      state.noteHydrating = true;
      noteBox.value = '';
      noteBox.placeholder = '输入后将把内容追加到所选图片备注末尾';
      state.noteHydrating = false;
    }
    renderTagSelectionForCurrent();
    updateCounter();
    return;
  }
  el('filename').textContent = it ? it.name : '—';
  el('rating').value = it ? (it.rating || 0) : 0;
  el('rating-val').textContent = it ? Number(it.rating || 0).toFixed(3) : '0.000';
  const w = state.natW || '--', h = state.natH || '--';
  if(state.mode==='viewer'){
    el('file-meta').textContent = `分辨率 ${w} × ${h} · 大小 ${it ? formatBytes(it.size||0) : '--'} · 修改时间 ${it ? formatTime(it.mtime) : '--'}`;
  } else {
    el('file-meta').textContent = `大小 ${it ? formatBytes(it.size||0) : '--'} · 修改时间 ${it ? formatTime(it.mtime) : '--'}`;
  }
  renderTagSelectionForCurrent();
  const noteBox = el('note-editor');
  if(noteBox){
    state.noteHydrating = true;
    noteBox.value = it ? (it.note || '') : '';
    noteBox.placeholder = '输入当前图片备注，自动保存';
    state.noteHydrating = false;
  }
  updateCounter();
}

async function saveCurrentNote(){
  const items = selectedItems();
  if(isMultiSelecting()){
    const noteVal = el('note-editor').value || '';
    if(!noteVal.trim()) return;
    state.noteSaving = true;
    try {
      for(const idx of state.selected){
        const it = state.items[idx];
        if(!it) continue;
        const base = state.batchNoteBase[idx] || '';
        const merged = base.trim() ? `${base}\n${noteVal}` : noteVal;
        it.note = merged;
        await api('/api/note',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,note:merged})});
      }
      recordBatchNoteBase();
    } finally {
      state.noteSaving = false;
    }
    return;
  }
  const it = curItem();
  if(!it) return;
  const noteVal = el('note-editor').value || '';
  it.note = noteVal;
  state.noteSaving = true;
  try {
    await api('/api/note',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,note:noteVal})});
  } finally {
    state.noteSaving = false;
  }
}

function ensureImageLoaded() { const it = curItem(); if (!it) { img.style.display='none'; el('empty').style.display='flex'; return; } el('empty').style.display='none'; state.fit = true; img.style.display='none'; img.style.transition = 'opacity 120ms ease-out'; img.onload = () => { state.natW = img.naturalWidth; state.natH = img.naturalHeight; img.style.display=''; fitToView(); updateCurrentUI(); }; img.src = '/api/image/' + encodeURIComponent(it.name); img.draggable = false; }
function fitToView() { if (!state.natW) return; const vw = viewer.clientWidth, vh = viewer.clientHeight; const z = Math.min(vw / state.natW, vh / state.natH, 1); state.zoom = z; state.tx = (vw - state.natW * z) / 2; state.ty = (vh - state.natH * z) / 2; applyTransform(); state.fit = true; }
function applyTransform() { img.style.width = state.natW + 'px'; img.style.height = state.natH + 'px'; img.style.transform = `matrix(${state.zoom}, 0, 0, ${state.zoom}, ${state.tx}, ${state.ty})`; }
viewer.addEventListener('wheel', e => { if (!state.natW || state.mode !== 'viewer') return; e.preventDefault(); syncTransformFromDom(); const rect = viewer.getBoundingClientRect(); const mx = e.clientX - rect.left, my = e.clientY - rect.top; const factor = e.deltaY < 0 ? 1.15 : 1/1.15; const nz = Math.max(0.05, Math.min(20, state.zoom * factor)); state.tx = mx - (mx - state.tx) * (nz / state.zoom); state.ty = my - (my - state.ty) * (nz / state.zoom); state.zoom = nz; state.fit = false; applyTransform(); }, {passive:false});
img.addEventListener('dragstart', e => e.preventDefault()); viewer.addEventListener('dragstart', e => e.preventDefault());
let dragging=false, lastX=0, lastY=0; viewer.addEventListener('mousedown', e => { if(e.button!==0) return; e.preventDefault(); dragging=true; lastX=e.clientX; lastY=e.clientY; viewer.classList.add('grabbing'); }); window.addEventListener('mousemove', e => { if(!dragging) return; state.tx += e.clientX-lastX; state.ty += e.clientY-lastY; lastX=e.clientX; lastY=e.clientY; state.fit=false; applyTransform(); }); window.addEventListener('mouseup', ()=>{ dragging=false; viewer.classList.remove('grabbing'); }); viewer.addEventListener('dblclick', () => setMode('grid')); window.addEventListener('resize', () => { updateTopbarOffset(); if(state.fit && state.mode === 'viewer') fitToView(); });
function next(delta) { const vis = getVisibleOrder(); if(!vis.length) return; const cur = state.current >=0 ? state.order[state.current] : -1; const curPos = vis.indexOf(cur); const base = curPos >= 0 ? curPos : 0; selectByOrderIndex(Math.max(0, Math.min(vis.length-1, base + delta))); }
function zoomWithFactor(factor){
  if(!curItem()) return;
  if(state.mode!=='viewer') setMode('viewer');
  if(!state.natW) return;
  const vw = viewer.clientWidth, vh = viewer.clientHeight;
  const mx = vw / 2, my = vh / 2;
  const nz = Math.max(0.05, Math.min(20, state.zoom * factor));
  state.tx = mx - (mx - state.tx) * (nz / state.zoom);
  state.ty = my - (my - state.ty) * (nz / state.zoom);
  state.zoom = nz;
  state.fit = false;
  applyTransform();
}
function syncTransformFromDom(){
  const t = getComputedStyle(img).transform;
  if(!t || t === 'none') return;
  const m = t.match(/^matrix\(([^)]+)\)$/);
  if(!m) return;
  const vals = m[1].split(',').map(v=>parseFloat(v.trim()));
  if(vals.length >= 6 && vals.every(Number.isFinite)){
    state.zoom = vals[0];
    state.tx = vals[4];
    state.ty = vals[5];
  }
}
function panBy(dx, dy){
  if(!curItem()) return;
  if(state.mode!=='viewer') setMode('viewer');
  if(!state.natW) return;
  // 先从 DOM 同步真实矩阵。部分浏览器在连续缩放后可能保留旧 transform 合成状态；
  // 滚轮能恢复正常, 正是因为滚轮路径会重写一次完整矩阵。这里让键盘平移也先重写完整矩阵。
  syncTransformFromDom();
  state.tx += dx;
  state.ty += dy;
  state.fit = false;
  applyTransform();
}
async function toggleTagByIndex(idx){
  const it = curItem();
  if(!it) return;
  if(idx < 0 || idx >= state.tags.length) return;
  await toggleTagOnCurrent(state.tags[idx]);
}
function isTypingTarget(target){
  if(!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || target.isContentEditable;
}
window.addEventListener('keydown', e => { if (isTypingTarget(e.target)) return; if(['ArrowLeft','ArrowUp','PageUp'].includes(e.key)) { e.preventDefault(); next(-1); } else if(['ArrowRight','ArrowDown','PageDown'].includes(e.key)) { e.preventDefault(); next(1); } else if(e.key === 's' || e.key === 'S') setMode('grid'); else if(e.key === 'd' || e.key === 'D') setMode('viewer'); else if(e.key === 'f' || e.key === 'F') setMode('tags'); else if(e.key === 'w' || e.key === 'W') toggleFullscreen(); else if(e.key === 'e' || e.key === 'E') fitToView(); else if(e.key === '=' || e.key === '+'){ e.preventDefault(); zoomWithFactor(1.15); } else if(e.key === '-' || e.key === '_'){ e.preventDefault(); zoomWithFactor(1/1.15); } else if(e.key === 'i' || e.key === 'I'){ e.preventDefault(); panBy(0, -40); } else if(e.key === 'k' || e.key === 'K'){ e.preventDefault(); panBy(0, 40); } else if(e.key === 'j' || e.key === 'J'){ e.preventDefault(); panBy(-40, 0); } else if(e.key === 'l' || e.key === 'L'){ e.preventDefault(); panBy(40, 0); } else if(/^Digit[1-9]$/.test(e.code)){ e.preventDefault(); toggleTagByIndex(parseInt(e.code.slice(5), 10)-1); } else if(e.code === 'Space'){ e.preventDefault(); if(curItem()){ if(state.mode==='viewer') setMode('grid'); else if(state.mode==='grid' || state.mode==='tags') setMode('viewer'); } } });
window.addEventListener('click', e => {
  if(state.mode === 'viewer' || !isMultiSelecting()) return;
  const withinGrid = e.target.closest('.grid-card');
  const withinTag = e.target.closest('.tag-card');
  const ctrlLike = e.ctrlKey || e.metaKey || e.shiftKey;
  if(withinGrid || withinTag || ctrlLike) return;
  const idx = state.current >= 0 ? state.order[state.current] : -1;
  if(idx >= 0) setSingleSelection(idx);
  else clearSelection(true);
  renderAll();
  updateCurrentUI();
});
el('prev-btn').onclick = () => next(-1); el('next-btn').onclick = () => next(1); el('fit-btn').onclick = () => { setMode('viewer'); setTimeout(fitToView, 60); }; el('full-btn').onclick = toggleFullscreen; function toggleFullscreen(){ if(!document.fullscreenElement) viewer.requestFullscreen().then(()=>{setMode('viewer'); setTimeout(fitToView,100)}); else document.exitFullscreen().then(()=>setTimeout(fitToView,100)); }
el('theme-btn').onclick = () => { state.light = !state.light; document.body.classList.toggle('light', state.light); el('theme-btn').textContent = state.light ? '☾' : '☼'; el('theme-btn').title = state.light ? '切换深色' : '切换浅色'; };
let ratingTimer=null; el('rating').oninput = e => { const v = parseFloat(e.target.value); if(isMultiSelecting()){
  el('rating-val').textContent = v.toFixed(3);
  clearTimeout(ratingTimer);
  ratingTimer = setTimeout(async()=>{
    for(const idx of state.selected){
      const it = state.items[idx];
      if(!it) continue;
      it.rating = v;
      await api('/api/metadata',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,rating:v})});
    }
    renderGrid(); renderTagBrowser(); updateCurrentUI();
  },160);
  return;
}
 const it = curItem(); const v2 = parseFloat(e.target.value); el('rating-val').textContent = v2.toFixed(3); if(!it) return; it.rating = v2; clearTimeout(ratingTimer); ratingTimer = setTimeout(()=>api('/api/metadata',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,rating:v2})}),160); renderGrid(); renderTagBrowser(); };
let noteTimer=null;
el('note-editor').addEventListener('input', ()=>{
  if(state.noteHydrating) return;
  const it = curItem();
  if(!it) return;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(()=>{ saveCurrentNote(); }, 220);
});
function renderTags() { const tl = el('tag-list'); tl.innerHTML = ''; if(!state.tags.length){ tl.innerHTML='<div class="tag-empty">还没有标签。先创建一个标签，然后点击它给当前图片标记。</div>'; return; } const targetItems = isMultiSelecting() ? selectedItems() : (curItem() ? [curItem()] : []); const selectedTags = buildTagIntersection(targetItems); state.tags.forEach(tag => { const c = document.createElement('button'); c.type='button'; c.className='tag-chip'; c.dataset.tag=tag; c.innerHTML = `<span class="dot" style="background:${tagColor(tag)}"></span><span>${tag}</span>`; c.onclick=()=>toggleTagOnCurrent(tag); if(selectedTags.includes(tag)) c.classList.add('selected'); tl.appendChild(c); }); }
function renderTagSelectionForCurrent(){ const targetItems = isMultiSelecting() ? selectedItems() : (curItem() ? [curItem()] : []); const selectedTags = buildTagIntersection(targetItems); document.querySelectorAll('#tag-list .tag-chip').forEach(c => c.classList.toggle('selected', selectedTags.includes(c.dataset.tag))); }
async function toggleTagOnCurrent(tag){ const targetIndices = isMultiSelecting() ? [...state.selected] : [state.items.indexOf(curItem())]; const valid = targetIndices.filter(idx => idx >= 0); if(!valid.length) return; for(const idx of valid){ const it = state.items[idx]; it.tags = it.tags.includes(tag) ? it.tags.filter(t=>t!==tag) : [...it.tags, tag]; await api('/api/metadata',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,tags:it.tags})}); } renderAll(); updateCurrentUI(); }
el('add-tag-btn').onclick = addNewTag; el('new-tag').addEventListener('keydown', e => { if(e.key==='Enter') addNewTag(); }); async function addNewTag(){ const v=el('new-tag').value.trim(); if(!v) return; if(v==='已导出'){ alert('“已导出”是系统保留标签，不能手动创建。'); return; } const color = Object.values(palette)[state.tags.length % Object.values(palette).length]; const r=await api('/api/tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'add',tag:v,color})}); state.tags=r.tags; state.tagColors = r.tagColors || state.tagColors; el('new-tag').value=''; renderAll(); }
function renderTagBrowser(){ const tv=el('tag-view'); tv.innerHTML=''; if(!state.tags.length){ tv.innerHTML='<div class="tag-empty">还没有标签。</div>'; return; } const showBadge = isMultiSelecting(); state.tags.forEach(tag => { const imgs = state.items.filter(it => it.tags.includes(tag)); const sec=document.createElement('section'); sec.className='tag-section'; sec.innerHTML=`<div class="tag-section-head"><div class="tag-section-title"><span class="tag-dot" style="background:${tagColor(tag)}"></span><span>${tag}</span></div><div class="tag-section-actions"><span>${imgs.length} 张</span><button class="btn expand-btn">展开</button></div></div><div class="tag-strip"></div>`; const strip=sec.querySelector('.tag-strip'); imgs.forEach(it => { const idx=state.items.indexOf(it); const pos=state.order.indexOf(idx); const selectOrder = state.selected.indexOf(idx); const card=document.createElement('div'); card.className='tag-card' + (selectOrder >= 0 ? ' selected':''); card.innerHTML=`${(showBadge && selectOrder >= 0) ? `<div class="select-badge">${selectOrder + 1}</div>` : ''}<img src="/api/thumb/${encodeURIComponent(it.name)}" loading="lazy"><div class="tag-card-name" title="${it.name}">${it.name}</div><button class="untag-btn">取消该标签</button>`; card.onclick=ev=>{ updateSelection(idx, ev, 'tags'); renderTagBrowser(); renderGrid(); updateCurrentUI(); }; card.ondblclick=()=>{ setSingleSelection(idx); setMode('viewer'); }; card.querySelector('.untag-btn').onclick=async ev=>{ ev.stopPropagation(); it.tags=it.tags.filter(t=>t!==tag); await api('/api/metadata',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:it.name,tags:it.tags})}); renderAll(); }; strip.appendChild(card); }); sec.querySelector('.expand-btn').onclick=()=>{ sec.classList.toggle('expanded'); sec.querySelector('.expand-btn').textContent = sec.classList.contains('expanded') ? '收起' : '展开'; }; tv.appendChild(sec); }); }
function renderManager(){ const list=el('manager-list'); list.innerHTML=''; if(!state.tags.length){ list.innerHTML='<div class="tag-empty">还没有标签。</div>'; return; } state.tags.forEach(tag => { const row=document.createElement('div'); row.className='manager-row'; row.innerHTML=`<input type="text" value="${tag}"><select class="color-select">${Object.entries(palette).map(([k,v])=>`<option value="${v}" ${tagColor(tag)===v?'selected':''}>${k}</option>`).join('')}</select><button class="btn save">保存</button><button class="btn del">删除</button>`; row.querySelector('.save').onclick=async()=>{ const newName=row.querySelector('input').value.trim(); const color=row.querySelector('select').value; if(!newName) return; if(newName !== tag){ if(newName==='已导出' && tag!=='已导出'){ alert('不能重命名为系统保留标签“已导出”。'); return; } const r=await api('/api/tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'rename',old:tag,new:newName,color})}); state.tags=r.tags; state.items.forEach(it=>it.tags=it.tags.map(x=>x===tag?newName:x)); delete state.tagColors[tag]; state.tagColors[newName]=color; } else { await api('/api/tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'color',tag,color})}); state.tagColors[tag]=color; } renderAll(); updateCurrentUI(); }; row.querySelector('.del').onclick=async()=>{ if(!confirm(`删除标签“${tag}”？图片本身不会被删除。`)) return; const r=await api('/api/tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',tag})}); state.tags=r.tags; delete state.tagColors[tag]; state.items.forEach(it=>it.tags=it.tags.filter(x=>x!==tag)); renderAll(); updateCurrentUI(); }; list.appendChild(row); }); }

el('hide-exported-btn').onclick = () => { state.hideExported = !state.hideExported; el('hide-exported-btn').textContent = `隐藏已导出: ${state.hideExported ? '开' : '关'}`; const vis=getVisibleOrder(); const cur=state.current>=0?state.order[state.current]:-1; if(vis.length && !vis.includes(cur)) state.current = state.order.indexOf(vis[0]); renderAll(); updateCurrentUI(); if(state.mode==='viewer') ensureImageLoaded(); };
el('refresh-btn').onclick = async () => { await loadAll(); if(state.mode==='viewer') ensureImageLoaded(); };
el('settings-btn').onclick = () => el('settings-dialog').classList.add('open');
el('close-settings').onclick = () => el('settings-dialog').classList.remove('open');
el('save-settings').onclick = async () => {
  const lo = parseFloat(el('rating-min-input').value);
  const hi = parseFloat(el('rating-max-input').value);
  const def = parseFloat(el('rating-default-input').value);
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || !Number.isFinite(def) || hi <= lo) { alert('请填写有效评分范围，最大值必须大于最小值。'); return; }
  const r = await api('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ratingMin:lo, ratingMax:hi, defaultRating:def})});
  state.settings = r.settings; configureRatingScale(); updateCurrentUI(); el('settings-dialog').classList.remove('open');
};
el('clear-close-btn').onclick = async () => {
  if (!confirm('确定清除本地 JSON 元数据和缩略图缓存，并关闭服务吗？此操作不可撤销。【备注文字存储在 notes.txt，不会被删除】')) return;
  await api('/api/clear_cache_shutdown', {method:'POST'});
  document.body.innerHTML = '<div style="height:100vh;display:flex;align-items:center;justify-content:center;font-family:sans-serif;color:#aaa;background:#191816;">缓存已清除，服务已关闭。可以关闭浏览器窗口。</div>';
};

el('manager-btn').onclick=()=>{ el('tag-manager').classList.add('open'); };
el('close-manager').onclick=()=>{ el('tag-manager').classList.remove('open'); document.body.classList.remove('tag-manager-open'); };
el('done-manager').onclick=()=>{ el('tag-manager').classList.remove('open'); document.body.classList.remove('tag-manager-open'); };
el('hide-panel').onclick=closeMarkPanel;
el('panel-toggle').onclick=openMarkPanel;
el('hide-help').onclick=()=>el('help-panel').classList.add('hidden');
el('help-toggle').onclick=()=>el('help-panel').classList.toggle('hidden');
el('reveal-folder-btn').onclick = async () => { const it=curItem(); const r=await api('/api/reveal_folder',{method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name: it ? it.name : ''})}); if(!r.ok) alert('无法打开文件夹'); };
el('open-file-btn').onclick = async () => { const it=curItem(); if(!it) return; const r=await api('/api/open_file',{method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:it.name})}); if(!r.ok) alert('无法打开文件'); };
el('export-btn').onclick=async()=>{ if(!confirm('将所有已打标签的图片复制到对应子文件夹')) return; const r=await api('/api/export',{method:'POST'}); alert(`导出完成，共复制 ${r.copied} 个文件。`); state.current=-1; await loadAll(); };
const gridRange=el('grid-size-range');
gridRange.oninput=e=>{ state.gridSize=parseInt(e.target.value,10); document.documentElement.style.setProperty('--grid-img-height', Math.round(state.gridSize*0.72)+'px'); renderGrid(); };
document.documentElement.style.setProperty('--grid-img-height', Math.round(state.gridSize*0.72)+'px');
document.querySelectorAll('#sort-slider button').forEach((b,i)=>b.onclick=()=>{ const old=curItem(); state.sortKey=b.dataset.sort; document.querySelectorAll('#sort-slider button').forEach(x=>x.classList.remove('active')); b.classList.add('active'); el('sort-pill').style.transform=`translateX(${i*100}%)`; applySort(); state.current = old ? Math.max(0, state.order.indexOf(state.items.indexOf(old))) : state.current; renderAll(); updateCurrentUI(); });
el('sort-dir-btn').onclick=()=>{ const old=curItem(); state.sortAsc=!state.sortAsc; el('sort-dir-btn').textContent=state.sortAsc?'↑':'↓'; applySort(); state.current = old ? Math.max(0, state.order.indexOf(state.items.indexOf(old))) : state.current; renderAll(); updateCurrentUI(); };
el('viewer-thumb-size').oninput=e=>{ el('viewer-shell').style.setProperty('--viewer-thumb-size', e.target.value+'px'); };
el('viewer-shell').style.setProperty('--viewer-thumb-size', el('viewer-thumb-size').value+'px');
let sideDrag=false;
el('viewer-resizer').addEventListener('mousedown', e=>{ sideDrag=true; e.preventDefault(); document.body.style.cursor='col-resize'; });
window.addEventListener('mousemove', e=>{ if(!sideDrag) return; const shell=el('viewer-shell'); const left=shell.getBoundingClientRect().left; const w=Math.max(120, Math.min(420, e.clientX-left)); shell.style.setProperty('--viewer-sidebar-width', w+'px'); if(state.fit) fitToView(); });
window.addEventListener('mouseup', ()=>{ sideDrag=false; document.body.style.cursor=''; });
setMode('grid'); setMarkOpenState(true); el('mark-panel').classList.remove('hidden'); loadAll();
</script>
</body>
</html>
"""


def open_browser():
    import time
    time.sleep(1.0)
    try:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    except Exception:
        pass


if __name__ == "__main__":
    print(f"图片选图工具 - 服务目录: {ROOT}")
    print(f"浏览器请打开: http://127.0.0.1:{PORT}")
    threading.Thread(target=open_browser, daemon=True).start()
    app.run(host="127.0.0.1", port=PORT, debug=False)
