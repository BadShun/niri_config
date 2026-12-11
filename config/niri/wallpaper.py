#!/usr/bin/env python3
"""Per-monitor wallpaper manager for Niri using mpvpaper (video) and swaybg (static)."""

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "niri"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "niri-wallpaper-thumbs"
LOCK_CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "niri-wallpaper-lock"
HYPRLOCK_BG_CONF = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hypr" / "hyprlock-backgrounds.conf"
RUNTIME_DIR = Path(f"/tmp/niri-wallpaper-{os.getuid()}")
PIDS_FILE = RUNTIME_DIR / "pids.json"
STATE_FILE = CONFIG_DIR / "wallpaper-state.json"
LOCAL_WALLPAPER_DIR = CONFIG_DIR / "wallpapers"
DEFAULT_STATIC = LOCAL_WALLPAPER_DIR / "dusk-mountains.png"
ROFI_THEME = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "rofi" / "niri-glass.rasi"

STEAM_WORKSHOP_DIRS = [
    Path.home() / ".local/share/Steam/steamapps/workshop/content/431960",
    Path.home() / ".steam/steam/steamapps/workshop/content/431960",
]

VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v", ".ogv"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def default_cfg() -> dict:
    return {"path": str(DEFAULT_STATIC), "muted": True}


def normalize_cfg(cfg: dict | None) -> dict:
    if not isinstance(cfg, dict):
        return default_cfg()
    return {
        "path": str(cfg.get("path") or DEFAULT_STATIC),
        "muted": bool(cfg.get("muted", True)),
    }


def load_state() -> dict:
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if "default" in data or "outputs" in data:
                    outputs = {}
                    raw_outputs = data.get("outputs") or {}
                    if isinstance(raw_outputs, dict):
                        for name, cfg in raw_outputs.items():
                            outputs[str(name)] = normalize_cfg(cfg)
                    return {
                        "default": normalize_cfg(data.get("default")),
                        "outputs": outputs,
                    }
                # Migrate legacy flat format {"path": ..., "muted": ...}
                if "path" in data:
                    return {
                        "default": normalize_cfg(data),
                        "outputs": {},
                    }
        except Exception:
            pass
    return {"default": default_cfg(), "outputs": {}}


def save_state(state: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_output_cfg(state: dict, output_name: str) -> dict:
    if output_name != "ALL" and output_name in state.get("outputs", {}):
        return normalize_cfg(state["outputs"][output_name])
    return normalize_cfg(state.get("default"))


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTS


def get_connected_outputs() -> tuple[list[dict], str | None]:
    outputs: list[dict] = []
    focused_name: str | None = None
    try:
        raw = subprocess.check_output(["niri", "msg", "--json", "outputs"], text=True, timeout=2)
        data = json.loads(raw)
        if isinstance(data, dict):
            for name, info in data.items():
                modes = info.get("modes") or []
                cur_idx = info.get("current_mode")
                res = ""
                if isinstance(cur_idx, int) and 0 <= cur_idx < len(modes):
                    m = modes[cur_idx]
                    res = f"{m.get('width')}×{m.get('height')}"
                make = (info.get("make") or "").strip()
                model = (info.get("model") or "").strip()
                desc_parts = [p for p in (make, model) if p and p.lower() != "unknown"]
                desc = " ".join(desc_parts)
                outputs.append({
                    "name": name,
                    "desc": desc,
                    "res": res,
                })
    except Exception:
        pass

    try:
        raw_f = subprocess.check_output(["niri", "msg", "--json", "focused-output"], text=True, timeout=2)
        fdata = json.loads(raw_f)
        if isinstance(fdata, dict) and fdata.get("name"):
            focused_name = str(fdata["name"])
    except Exception:
        pass

    # Put focused output first, then alphabetical
    outputs.sort(key=lambda o: (0 if o["name"] == focused_name else 1, o["name"]))
    return outputs, focused_name


def discover_wallpapers() -> list[dict]:
    items: list[dict] = []
    seen_paths: set[str] = set()

    # 1. Steam Wallpaper Engine Workshop video items
    seen_workshop_ids: set[str] = set()
    for base in STEAM_WORKSHOP_DIRS:
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or entry.name in seen_workshop_ids:
                continue
            pj = entry / "project.json"
            if not pj.is_file():
                continue
            try:
                meta = json.loads(pj.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                continue
            if str(meta.get("type", "")).lower() != "video":
                continue
            rel_file = meta.get("file", "")
            if not rel_file:
                continue
            media_path = (entry / rel_file).resolve()
            if not media_path.is_file() or not is_video(media_path):
                continue
            seen_workshop_ids.add(entry.name)
            seen_paths.add(str(media_path))

            preview = None
            rel_preview = meta.get("preview", "")
            if rel_preview and (entry / rel_preview).is_file():
                preview = (entry / rel_preview).resolve()
            else:
                for cand in ("preview.jpg", "preview.png", "preview.gif"):
                    if (entry / cand).is_file():
                        preview = (entry / cand).resolve()
                        break

            title = str(meta.get("title") or entry.name).replace("\n", " ").replace("\t", " ").strip()
            items.append({
                "id": entry.name,
                "title": title,
                "kind": "video",
                "source": "Steam",
                "path": str(media_path),
                "preview": str(preview) if preview else "",
            })

    # 2. Local wallpapers in ~/.config/niri/wallpapers
    if LOCAL_WALLPAPER_DIR.is_dir():
        for f in sorted(LOCAL_WALLPAPER_DIR.iterdir()):
            if not f.is_file():
                continue
            resolved = str(f.resolve())
            if resolved in seen_paths:
                continue
            ext = f.suffix.lower()
            if ext in VIDEO_EXTS:
                items.append({
                    "id": f.stem,
                    "title": f.stem,
                    "kind": "video",
                    "source": "本地",
                    "path": resolved,
                    "preview": "",
                })
            elif ext in IMAGE_EXTS:
                items.append({
                    "id": f.stem,
                    "title": f.stem,
                    "kind": "image",
                    "source": "本地静态",
                    "path": resolved,
                    "preview": resolved,
                })

    items.sort(key=lambda x: (0 if x["kind"] == "video" else 1, x["title"].lower()))
    return items


def title_for_path(path_str: str, items: list[dict]) -> str:
    for it in items:
        if it["path"] == path_str:
            return it["title"]
    return Path(path_str).stem if path_str else "未设置"


def ensure_thumbnail(item: dict) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = item["id"].replace("/", "_")
    thumb = CACHE_DIR / f"{key}.png"
    if thumb.is_file() and thumb.stat().st_size > 0:
        return str(thumb)

    preview = item.get("preview", "")
    magick = shutil.which("magick")
    ffmpeg = shutil.which("ffmpeg")

    if preview and Path(preview).is_file():
        if magick:
            res = subprocess.run(
                [
                    magick,
                    f"{preview}[0]",
                    "-thumbnail", "192x108^",
                    "-gravity", "center",
                    "-extent", "192x108",
                    str(thumb),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if res.returncode == 0 and thumb.is_file() and thumb.stat().st_size > 0:
                return str(thumb)
        if Path(preview).suffix.lower() in {".png", ".jpg", ".jpeg"}:
            return preview

    if item["kind"] == "video" and ffmpeg:
        res = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-ss", "00:00:01",
                "-i", item["path"],
                "-frames:v", "1",
                "-vf", "scale=192:108:force_original_aspect_ratio=increase,crop=192:108",
                str(thumb),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode == 0 and thumb.is_file() and thumb.stat().st_size > 0:
            return str(thumb)

    return ""


def ensure_lock_image(media_path_str: str) -> Path:
    target = Path(media_path_str).expanduser()
    if not target.is_file():
        return DEFAULT_STATIC
    resolved = target.resolve()
    if not is_video(resolved):
        return resolved

    LOCK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    st = resolved.stat()
    key = hashlib.sha1(f"{resolved}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()[:16]
    out = LOCK_CACHE_DIR / f"{key}.jpg"
    if out.is_file() and out.stat().st_size > 0:
        return out

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        for seek in ("00:00:01", "00:00:00"):
            tmp = LOCK_CACHE_DIR / f".{key}.{os.getpid()}.tmp.jpg"
            res = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-ss", seek,
                    "-i", str(resolved),
                    "-frames:v", "1",
                    "-q:v", "2",
                    str(tmp),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                os.replace(tmp, out)
                return out
            tmp.unlink(missing_ok=True)

    # Fallback to Steam workshop preview image if present in the same directory
    for cand in ("preview.jpg", "preview.png"):
        p = resolved.parent / cand
        if p.is_file():
            return p.resolve()

    return DEFAULT_STATIC


def format_hyprlock_bg_block(monitor: str, img_path: Path) -> str:
    return (
        "background {\n"
        f"    monitor = {monitor}\n"
        f"    path = {img_path}\n"
        "    color = rgb(22, 26, 41)\n"
        "    blur_passes = 2\n"
        "    blur_size = 6\n"
        "    noise = 0.0117\n"
        "    contrast = 0.92\n"
        "    brightness = 0.72\n"
        "    vibrancy = 0.18\n"
        "}\n"
    )


def sync_hyprlock_backgrounds(state: dict, output_names: list[str] | None = None) -> None:
    if not HYPRLOCK_BG_CONF.parent.is_dir():
        return

    if output_names is None:
        outputs, _ = get_connected_outputs()
        output_names = [o["name"] for o in outputs]

    header = "# Auto-generated by ~/.config/niri/wallpaper.py\n\n"
    if not output_names:
        img = ensure_lock_image(normalize_cfg(state.get("default"))["path"])
        content = header + format_hyprlock_bg_block("", img)
    else:
        per_out = {name: ensure_lock_image(get_output_cfg(state, name)["path"]) for name in output_names}
        unique_imgs = set(per_out.values())
        if len(unique_imgs) == 1:
            content = header + format_hyprlock_bg_block("", next(iter(unique_imgs)))
        else:
            blocks = [
                "background {\n"
                "    monitor =\n"
                "    color = rgb(22, 26, 41)\n"
                "}\n"
            ]
            for name in output_names:
                blocks.append(format_hyprlock_bg_block(name, per_out[name]))
            content = header + "\n".join(blocks)

    tmp = HYPRLOCK_BG_CONF.parent / f".hyprlock-backgrounds.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, HYPRLOCK_BG_CONF)


def ipc_socket_for(scope: str) -> Path:
    safe = scope.replace("/", "_")
    return RUNTIME_DIR / f"mpv-{safe}.sock"


def load_pids() -> dict:
    if PIDS_FILE.is_file():
        try:
            data = json.loads(PIDS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_pids(pids: dict) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    PIDS_FILE.write_text(json.dumps(pids, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pid_is_wallpaper_proc(pid: int) -> bool:
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        return comm in {"mpvpaper", "swaybg"}
    except Exception:
        return False


def kill_pid(pid: int) -> None:
    if not pid_is_wallpaper_proc(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(20):
        if not pid_is_wallpaper_proc(pid):
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def stop_scope(scope: str, pids: dict) -> None:
    info = pids.pop(scope, None)
    if isinstance(info, dict) and isinstance(info.get("pid"), int):
        kill_pid(info["pid"])
    try:
        ipc_socket_for(scope).unlink(missing_ok=True)
    except Exception:
        pass


def stop_all_wallpapers() -> None:
    pids = load_pids()
    for scope in list(pids.keys()):
        stop_scope(scope, pids)
    # Also clean up any untracked mpvpaper / swaybg processes (e.g. from older versions)
    for proc in ("mpvpaper", "swaybg"):
        subprocess.run(["pkill", "-x", proc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(15):
        r1 = subprocess.run(["pgrep", "-x", "mpvpaper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        r2 = subprocess.run(["pgrep", "-x", "swaybg"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r1.returncode != 0 and r2.returncode != 0:
            break
        time.sleep(0.05)
    if RUNTIME_DIR.is_dir():
        for sock in RUNTIME_DIR.glob("mpv-*.sock"):
            sock.unlink(missing_ok=True)
    # Clean legacy socket path if present
    Path(f"/tmp/niri-mpvpaper-{os.getuid()}.sock").unlink(missing_ok=True)
    save_pids({})


def spawn_for_scope(scope: str, cfg: dict, pids: dict) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(cfg["path"]).expanduser()
    if not target.is_file():
        target = DEFAULT_STATIC
    muted = bool(cfg.get("muted", True))

    mpvpaper = shutil.which("mpvpaper")
    swaybg = shutil.which("swaybg")

    if is_video(target) and mpvpaper:
        sock = ipc_socket_for(scope)
        sock.unlink(missing_ok=True)
        mpv_opts = [
            "loop-file=inf",
            "panscan=1.0",
            "hwdec=auto-safe",
            "profile=fast",
            "no-osc",
            "no-osd-bar",
            "no-input-default-bindings",
            f"input-ipc-server={sock}",
        ]
        if muted:
            mpv_opts.insert(0, "no-audio")

        proc = subprocess.Popen(
            [mpvpaper, "-o", " ".join(mpv_opts), scope, str(target)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        pids[scope] = {
            "pid": proc.pid,
            "kind": "mpvpaper",
            "path": str(target),
            "muted": muted,
        }
    elif swaybg and target.is_file():
        out_arg = "*" if scope == "ALL" else scope
        proc = subprocess.Popen(
            [swaybg, "-o", out_arg, "-i", str(target), "-m", "fill"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        pids[scope] = {
            "pid": proc.pid,
            "kind": "swaybg",
            "path": str(target),
            "muted": muted,
        }


def live_wallpaper_pids() -> set[int]:
    found: set[int] = set()
    for proc in ("mpvpaper", "swaybg"):
        res = subprocess.run(["pgrep", "-x", proc], text=True, capture_output=True)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                line = line.strip()
                if line.isdigit():
                    found.add(int(line))
    return found


def apply_state(state: dict, changed_output: str | None = None) -> None:
    outputs, _ = get_connected_outputs()
    output_names = [o["name"] for o in outputs]

    if not output_names:
        stop_all_wallpapers()
        pids: dict = {}
        spawn_for_scope("ALL", normalize_cfg(state.get("default")), pids)
        save_pids(pids)
        sync_hyprlock_backgrounds(state, output_names)
        return

    resolved = {name: get_output_cfg(state, name) for name in output_names}
    unique_cfgs = {(c["path"], c["muted"]) for c in resolved.values()}

    # Optimization: if all connected outputs share the exact same wallpaper & mute state,
    # run a single shared process ("ALL") to avoid decoding the same video twice.
    if len(unique_cfgs) == 1:
        only_cfg = next(iter(resolved.values()))
        stop_all_wallpapers()
        pids = {}
        spawn_for_scope("ALL", only_cfg, pids)
        save_pids(pids)
        sync_hyprlock_backgrounds(state, output_names)
        return

    # Different outputs have different wallpapers: manage one process per output.
    pids = load_pids()
    tracked_pids = {
        info["pid"]
        for info in pids.values()
        if isinstance(info, dict) and isinstance(info.get("pid"), int)
    }
    has_untracked = bool(live_wallpaper_pids() - tracked_pids)
    has_shared = "ALL" in pids and isinstance(pids["ALL"].get("pid"), int) and pid_is_wallpaper_proc(pids["ALL"]["pid"])

    if has_shared or has_untracked or changed_output is None or changed_output == "ALL":
        # Transitioning from shared mode, untracked processes, or full startup: cleanly restart per-output
        stop_all_wallpapers()
        pids = {}
        for name in output_names:
            spawn_for_scope(name, resolved[name], pids)
        save_pids(pids)
        sync_hyprlock_backgrounds(state, output_names)
        return

    # Already running in per-output mode: only restart the changed output (zero flicker on others!)
    if changed_output in resolved:
        stop_scope(changed_output, pids)
        spawn_for_scope(changed_output, resolved[changed_output], pids)
        # Ensure all other connected outputs still have live processes
        for name in output_names:
            if name == changed_output:
                continue
            info = pids.get(name)
            if not (isinstance(info, dict) and isinstance(info.get("pid"), int) and pid_is_wallpaper_proc(info["pid"])):
                spawn_for_scope(name, resolved[name], pids)
        save_pids(pids)
    sync_hyprlock_backgrounds(state, output_names)


def send_ipc(sock_path: Path, command: list) -> bool:
    if not sock_path.exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(str(sock_path))
            payload = (json.dumps({"command": command}) + "\n").encode("utf-8")
            s.sendall(payload)
        return True
    except Exception:
        return False


def active_sockets_for(target: str) -> list[Path]:
    if not RUNTIME_DIR.is_dir():
        return []
    if target == "ALL":
        return sorted(RUNTIME_DIR.glob("mpv-*.sock"))
    s_target = ipc_socket_for(target)
    if s_target.exists():
        return [s_target]
    s_all = ipc_socket_for("ALL")
    if s_all.exists():
        return [s_all]
    return []


def cmd_start() -> None:
    state = load_state()
    apply_state(state, changed_output=None)


def resolve_wallpaper_arg(arg: str) -> str:
    p = Path(arg).expanduser()
    if p.is_file():
        return str(p.resolve())
    matches = [it for it in discover_wallpapers() if it["id"] == arg]
    if not matches:
        print(f"未找到壁纸: {arg}", file=sys.stderr)
        sys.exit(1)
    return matches[0]["path"]


def cmd_set(arg: str, target: str = "ALL") -> None:
    state = load_state()
    media_path = resolve_wallpaper_arg(arg)
    if target == "ALL":
        muted = bool(state.get("default", {}).get("muted", True))
        state["default"] = {"path": media_path, "muted": muted}
        state["outputs"] = {}
    else:
        cur = get_output_cfg(state, target)
        state.setdefault("outputs", {})[target] = {
            "path": media_path,
            "muted": bool(cur.get("muted", True)),
        }
    save_state(state)
    apply_state(state, changed_output=target)


def cmd_toggle_mute(target: str = "ALL") -> None:
    state = load_state()
    if target == "ALL":
        muted = not bool(state.get("default", {}).get("muted", True))
        state.setdefault("default", default_cfg())["muted"] = muted
        for name in list(state.get("outputs", {}).keys()):
            state["outputs"][name]["muted"] = muted
    else:
        cur = get_output_cfg(state, target)
        cur["muted"] = not bool(cur.get("muted", True))
        state.setdefault("outputs", {})[target] = cur
    save_state(state)
    apply_state(state, changed_output=target)


def cmd_toggle_pause(target: str = "ALL") -> None:
    for sock in active_sockets_for(target):
        send_ipc(sock, ["cycle", "pause"])


def cmd_list() -> None:
    state = load_state()
    outputs, _ = get_connected_outputs()
    active_paths = {get_output_cfg(state, o["name"])["path"] for o in outputs} or {state["default"]["path"]}
    for it in discover_wallpapers():
        mark = "*" if it["path"] in active_paths else " "
        print(f"{mark} [{it['kind']:5s}] {it['id']:12s}  {it['title']}")


def cmd_status() -> None:
    state = load_state()
    items = discover_wallpapers()
    outputs, focused = get_connected_outputs()
    for o in outputs:
        cfg = get_output_cfg(state, o["name"])
        title = title_for_path(cfg["path"], items)
        focus_tag = " [当前屏幕]" if o["name"] == focused else ""
        mute_tag = "静音" if cfg["muted"] else "有声"
        print(f"{o['name']}{focus_tag} ({o['res']}): {title} ({mute_tag})")


def run_rofi(rows: list[str], placeholder: str, prompt: str, show_icons: bool, width: str = "760px", lines: int = 6) -> int | None:
    rofi_cmd = ["rofi"]
    icon_css = (
        "element-icon { size: 96px; vertical-align: 0.5; }"
        if show_icons
        else "element-icon { enabled: false; }"
    )
    if ROFI_THEME.is_file():
        rofi_cmd += [
            "-no-config",
            "-theme", str(ROFI_THEME),
            "-theme-str",
            f"""
                entry {{ placeholder: "{placeholder}"; }}
                window {{ width: {width}; }}
                mainbox {{ spacing: 10px; }}
                element {{ spacing: 14px; padding: 8px 14px; }}
                {icon_css}
                element-text {{ vertical-align: 0.5; }}
                listview {{ lines: {lines}; require-input: false; cycle: false; }}
            """,
        ]
    elif show_icons:
        rofi_cmd += ["-theme-str", f"element-icon {{ size: 96px; }} listview {{ lines: {lines}; }}"]

    rofi_cmd += [
        "-dmenu",
        "-i",
        "-no-custom",
        "-p", prompt,
        "-format", "i",
    ]
    if show_icons:
        rofi_cmd.append("-show-icons")

    res = subprocess.run(
        rofi_cmd,
        input="\n".join(rows),
        text=True,
        capture_output=True,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        return int(res.stdout.strip())
    except ValueError:
        return None


def pick_target_menu(outputs: list[dict], focused: str | None, state: dict, items: list[dict]) -> tuple[str, str] | None:
    rows: list[str] = []
    actions: list[tuple[str, str]] = []

    rows.append("全部显示器（同步设置相同壁纸）")
    actions.append(("target", "ALL"))

    for o in outputs:
        cfg = get_output_cfg(state, o["name"])
        cur_title = title_for_path(cfg["path"], items)
        if len(cur_title) > 28:
            cur_title = cur_title[:27] + "…"
        focus_tag = " [当前屏幕]" if o["name"] == focused else ""
        detail = " ".join(p for p in (o["desc"], f"({o['res']})" if o["res"] else "") if p)
        detail_part = f" · {detail}" if detail else ""
        rows.append(f"{o['name']}{focus_tag}{detail_part}  ｜  {cur_title}")
        actions.append(("target", o["name"]))

    if active_sockets_for("ALL"):
        rows.append("暂停 / 恢复全部动态壁纸")
        actions.append(("toggle-pause", "ALL"))

    idx = run_rofi(
        rows=rows,
        placeholder="选择要设置壁纸的显示器",
        prompt="显示器",
        show_icons=False,
        width="760px",
        lines=min(len(rows), 8),
    )
    if idx is None or idx < 0 or idx >= len(actions):
        return None
    return actions[idx]


def pick_wallpaper_menu(target: str, multi_monitor: bool, state: dict, items: list[dict]) -> str:
    """Returns 'back' to go back to target menu, or 'done'."""
    cfg = get_output_cfg(state, target)
    cur_path = cfg["path"]
    muted = bool(cfg["muted"])

    rows: list[str] = []
    actions: list[tuple[str, str]] = []

    if multi_monitor:
        rows.append("← 返回选择显示器")
        actions.append(("back", ""))

    mute_label = "切换声音（当前：静音 → 开启声音）" if muted else "切换声音（当前：有声 → 静音）"
    rows.append(mute_label)
    actions.append(("toggle-mute", ""))

    if active_sockets_for(target):
        rows.append("暂停 / 恢复当前动态壁纸")
        actions.append(("toggle-pause", ""))

    for it in items:
        tag = "[动态]" if it["kind"] == "video" else "[静态]"
        prefix = "● " if it["path"] == cur_path else ""
        label = f"{prefix}{tag} {it['title']}"
        thumb = ensure_thumbnail(it)
        if thumb:
            rows.append(f"{label}\0icon\x1f{thumb}")
        else:
            rows.append(label)
        actions.append(("set", it["path"]))

    target_label = "全部显示器" if target == "ALL" else target
    idx = run_rofi(
        rows=rows,
        placeholder=f"搜索壁纸 → {target_label}",
        prompt=f"壁纸 ({target_label})",
        show_icons=True,
        width="760px",
        lines=6,
    )
    if idx is None or idx < 0 or idx >= len(actions):
        return "done"

    act, val = actions[idx]
    if act == "back":
        return "back"
    if act == "toggle-mute":
        cmd_toggle_mute(target)
    elif act == "toggle-pause":
        cmd_toggle_pause(target)
    elif act == "set":
        cmd_set(val, target)
    return "done"


def cmd_menu(forced_target: str | None = None) -> None:
    items = discover_wallpapers()
    outputs, focused = get_connected_outputs()
    multi = len(outputs) >= 2

    if forced_target:
        state = load_state()
        pick_wallpaper_menu(forced_target, multi_monitor=False, state=state, items=items)
        return

    if not multi:
        state = load_state()
        target = outputs[0]["name"] if outputs else "ALL"
        pick_wallpaper_menu(target, multi_monitor=False, state=state, items=items)
        return

    while True:
        state = load_state()
        picked = pick_target_menu(outputs, focused, state, items)
        if picked is None:
            return
        act, val = picked
        if act == "toggle-pause":
            cmd_toggle_pause(val)
            return
        if act == "target":
            res = pick_wallpaper_menu(val, multi_monitor=True, state=state, items=items)
            if res != "back":
                return


def main() -> None:
    parser = argparse.ArgumentParser(description="Niri per-monitor wallpaper manager")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("start", help="Apply saved wallpapers")

    p_menu = sub.add_parser("menu", help="Open rofi wallpaper picker")
    p_menu.add_argument("-o", "--output", default=None, help="Target output name or ALL")

    p_set = sub.add_parser("set", help="Set wallpaper by workshop ID or file path")
    p_set.add_argument("target_media", help="Workshop ID or file path")
    p_set.add_argument("-o", "--output", default="ALL", help="Target output name or ALL")

    p_mute = sub.add_parser("toggle-mute", help="Toggle audio mute")
    p_mute.add_argument("-o", "--output", default="ALL", help="Target output name or ALL")

    p_pause = sub.add_parser("toggle-pause", help="Pause/resume video wallpaper")
    p_pause.add_argument("-o", "--output", default="ALL", help="Target output name or ALL")

    sub.add_parser("list", help="List available wallpapers")
    sub.add_parser("status", help="Show current wallpaper per output")
    sub.add_parser("sync-lock", help="Sync hyprlock backgrounds with current wallpapers")

    args = parser.parse_args()
    cmd = args.cmd or "menu"

    if cmd == "start":
        cmd_start()
    elif cmd == "menu":
        cmd_menu(args.output)
    elif cmd == "set":
        cmd_set(args.target_media, args.output)
    elif cmd == "toggle-mute":
        cmd_toggle_mute(args.output)
    elif cmd == "toggle-pause":
        cmd_toggle_pause(args.output)
    elif cmd == "list":
        cmd_list()
    elif cmd == "status":
        cmd_status()
    elif cmd == "sync-lock":
        sync_hyprlock_backgrounds(load_state())


if __name__ == "__main__":
    main()
