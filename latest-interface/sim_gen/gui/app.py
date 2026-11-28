# -*- coding: utf-8 -*-
"""
app.py —— 场景配置界面 v2（2026-10-25 组会改造版）
================================================================
本次组会老师的要求，逐条对应：

  1. "传感器性能是死的，不能随便配"      → 传感器库（sensor_library.py），
                                            界面只能"选型号 + 摆位置"
  2. "雷达不能悬空放"                    → 传感器默认"贴地"（高度=场景地面海拔），
                                            有向型号（扇区雷达/光电）要给探测方向
  3. "数据库要分表，不能笼统一张表"       → 库表（sensor_library.py，独立版本化）
                                            与 布设表（想定 YAML 里只引用型号 key）分离
  4. "想定(scenario)编辑与运行分离"      → 配置完存成命名想定+描述；运行=运行某个想定，
                                            运行中界面锁定，不允许改配置
  5. "每个传感器选算法 + 一个融合算法"    → 算法配置页签，下拉框
  6. "界面太长，一拖到底看不清"          → 分成 5 个页签，每页内容都短
  7. "要有处理中心/主控站"               → 想定信息里可配置主控站位置（先理想化）

用法：
    python gui/app.py      然后浏览器打开 http://127.0.0.1:8000

界面产出的 JSON 就是 MQTT 上要发的 simStart 消息体（引擎已向前兼容新增字段）。
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # F:/sim_gen
CONFIG_DIR = os.path.join(ROOT, "configs")
SCEN_DIR = os.path.join(CONFIG_DIR, "想定库")       # 界面保存的想定统一放这里（老师：文件夹归类）
TILE_DIR = os.path.join(HERE, "static", "tilecache")
_TILE_FAIL = {}          # 近期下载失败的瓦片 (z,x,y) -> 时间戳，短时不再重试
USER_LIB_PATH = os.path.join(HERE, "sensor_library_user.json")
sys.path.insert(0, HERE)
from sensor_library import (SENSOR_LIBRARY, ALGORITHMS,          # noqa: E402
                            FUSION_ALGORITHMS, LIB_VERSION)
import auth                                                       # noqa: E402
from subsystem_services import (                                  # noqa: E402
    CESIUM_ROOT, CESIUM_TYPES, MODALITY_FIGS, SITUATION_FIGS,
    _archive_situation_result, _latest_sim_dir, _run_scene_fusion,
    _set_active_situation, _situation_cesium, _ue_start_active_situation,
    _situation_modalities, _situation_pursuit, _run_situation_pursuit,
    _ue_log_tail, _ue_read_status,
    _ue_start_runtime, _ue_stop_runtime, _ue_zoom_overview, _ue_sync_scene,
    _ue_overview_pan,
    _ue_physical_view, _ue_physical_capture, UE_RUNTIME_LOCK,
)

auth.init_db()
DEMO_ACCOUNTS = auth.seed_demo()          # 首次运行建两个演示账号（已存在则跳过）

# 界面上新增的型号存 JSON（老师 10-29：加库不改代码，直观操作）
def _load_user_lib() -> dict:
    if os.path.isfile(USER_LIB_PATH):
        try:
            with open(USER_LIB_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

USER_LIB = _load_user_lib()

def _merged_library() -> dict:
    lib = dict(SENSOR_LIBRARY)
    for k, v in USER_LIB.items():
        lib[k] = dict(v)
        lib[k]["_user"] = True
    return lib

MLIB = _merged_library()

# 界面自定义目标（名称 → 参数预设），与内置 PRESET 在前端合并
USER_TGT_PATH = os.path.join(HERE, "target_library_user.json")


def _load_user_targets() -> dict:
    if os.path.isfile(USER_TGT_PATH):
        try:
            with open(USER_TGT_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_user_targets(d: dict) -> None:
    with open(USER_TGT_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


try:
    import yaml                                     # 载入想定时用
    _HAS_YAML = True
except Exception:
    _HAS_YAML = False


# ---------------------------------------------------------------- Python 选择
def _python_has_runtime(exe: str) -> bool:
    """Check the imports used by the offline generator in a child process."""
    if not exe or not os.path.isfile(exe):
        return False
    try:
        result = subprocess.run(
            [exe, "-c", "import numpy, yaml"],
            capture_output=True,
            timeout=30,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _find_python() -> str:
    """Find an interpreter with both numpy and PyYAML installed.

    The GUI is sometimes started by a base Conda interpreter while the project
    dependencies live in the AirSim environment.  Keep the current interpreter
    as a candidate, but also inspect that sibling environment before falling
    back to an unusable interpreter.
    """
    current_prefix = getattr(sys, "base_prefix", sys.prefix)
    cands = [
        os.environ.get("SIMGEN_PYTHON", ""),
        os.path.join(ROOT, ".venv", "Scripts", "python.exe"),
        os.path.join(ROOT, ".venv", "bin", "python"),
        sys.executable,
        os.path.join(current_prefix, "envs", "airsim_env", "python.exe"),
        r"C:\miniconda3\envs\airsim_env\python.exe",
        r"D:\conda\python.exe",
    ]
    seen = set()
    for exe in cands:
        exe = os.path.abspath(exe) if exe else ""
        if not exe or exe in seen:
            continue
        seen.add(exe)
        if _python_has_runtime(exe):
            return exe
    # Keep the GUI available so it can report an actionable dependency error.
    return sys.executable


PYEXE = _find_python()
PYEXE_READY = _python_has_runtime(PYEXE)


# ---------------------------------------------------------------- YAML 序列化
def _to_yaml(obj) -> str:
    """优先 PyYAML；没有 PyYAML 时退化为 JSON 文本（JSON 是合法的 YAML 子集，
    yaml.safe_load / json.loads 都能读回来，绝不会再产生错误缩进）。"""
    try:
        import yaml
        return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False,
                              default_flow_style=None, width=200)
    except ImportError:
        return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def _load_yaml_file(path: str):
    """Load a scenario even when the GUI host Python has no PyYAML.

    The GUI may be launched by a minimal/base interpreter while ``PYEXE``
    points at the runtime used by the generator.  Parse in that runtime as a
    fallback instead of feeding a YAML file (which starts with comments) to
    ``json.loads``.
    """
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()

    if _HAS_YAML:
        data = yaml.safe_load(text)
    elif PYEXE_READY:
        code = (
            "import json, sys, yaml; "
            "data = yaml.safe_load(open(sys.argv[1], encoding='utf-8')); "
            # The child process may use the Windows console code page for a
            # piped stdout stream.  ASCII JSON avoids mojibake before the
            # parent decodes the result as UTF-8.
            "print(json.dumps(data, ensure_ascii=True))"
        )
        result = subprocess.run(
            [PYEXE, "-c", code, path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "未知 YAML 错误").strip()
            raise ValueError(detail)
        data = json.loads(result.stdout)
    else:
        # This only supports files written as JSON by the dependency-free
        # serializer; real YAML requires installing PyYAML.
        data = json.loads(text)

    if data is None:
        raise ValueError("想定文件为空")
    if not isinstance(data, dict):
        raise ValueError(f"想定根节点必须是对象，实际为 {type(data).__name__}")
    return data


# ---------------------------------------------------------------- 前端页面
WEB_DIR = os.path.join(HERE, "web")


def _web(name: str) -> str:
    """读 gui/web/ 下的页面（前端与后端分离，方便直接改样式）。"""
    with open(os.path.join(WEB_DIR, name), "r", encoding="utf-8") as f:
        return f.read()




# ---------------------------------------------------------------- 校验逻辑
def _check_scene(obj: dict):
    """轻量结构校验（真正严谨的字段校验在 simgen/validator.py）。"""
    notes, errs = [], []
    sc = obj.get("scene", obj)
    center = sc.get("center") or []
    if len(center) != 3:
        errs.append("center 必须是 [经度, 纬度, 椭球高] 三个数")
    else:
        lon, lat = center[0], center[1]
        if not (-180 <= lon <= 180) or not (-90 <= lat <= 90):
            errs.append(f"中心经纬度超出范围：{lon}, {lat}")
    if float(sc.get("duration_s", 0)) <= 0:
        errs.append("duration_s 必须 > 0")
    if float(sc.get("step_ms", 0)) <= 0:
        errs.append("step_ms 必须 > 0")
    st = str(sc.get("start_time", ""))
    if len(st) != 17 or not st.isdigit():
        notes.append(f"提示：start_time '{st}' 不是 17 位（YYYYMMDDHHMMSSCC），与接口文档示例不一致")

    tg = sc.get("targets") or []
    if not tg:
        errs.append("至少要有一个目标（targets 为空）")
    for t in tg:
        wp = t.get("waypoints") or []
        if len(wp) < 2:
            errs.append(f"目标 {t.get('id')} 的航点少于 2 个，无法生成航迹")
        for w in wp:
            if len(w) != 3:
                errs.append(f"目标 {t.get('id')} 的航点必须是 [经度,纬度,高度]")
                break

    ss = sc.get("sensors") or []
    if not ss:
        errs.append("至少要有一个传感器（sensors 为空）")
    by_kind = {}
    for s in ss:
        by_kind[s.get("kind", "?")] = by_kind.get(s.get("kind", "?"), 0) + 1
        if len(s.get("position") or []) != 3:
            errs.append(f"传感器 {s.get('id')} 的 position 必须是 [经度,纬度,高度]")
        # 贴地检查（老师：雷达不能悬空放）
        mount = s.get("mount")
        if mount != "ground":
            c_alt = (center[2] if len(center) == 3 else None)
            p_alt = (s.get("position") or [None, None, None])[2]
            if c_alt is not None and p_alt is not None and abs(p_alt - c_alt) > 1.0:
                notes.append(f"提示：传感器 {s.get('name', s.get('id'))} 高度与地面海拔差 "
                             f"{p_alt - c_alt:+.0f}m（非贴地），请确认是有意架高（如楼顶/铁塔）")
        # 有向传感器必须有探测方向
        lib = MLIB.get(s.get("sensor_model", ""), {})
        if lib.get("directional") and "boresight_az_deg" not in s:
            notes.append(f"提示：{lib.get('model')} 是有向传感器，建议确认探测方位角")
    if by_kind.get("passive_radar", 0) == 1:
        notes.append("提示：被动雷达只有 1 站——单站只能测向、不能定位，"
                     "建议至少 2 站（工程常用 3 站）交叉定位")
    kin = [tuple(round(float(v), 5) for v in s.get("position", [0, 0, 0])) for s in ss
           if s.get("kind") == "passive_radar"]
    if len(kin) >= 3:
        (x1, y1), (x2, y2), (x3, y3) = kin[0][:2], kin[1][:2], kin[2][:2]
        area = abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1))
        if area < 1e-7:
            notes.append("⚠️ 被动雷达 3 站接近共线，交叉定位会退化（误差爆炸），请把站拉开成三角形")
    return errs, notes


# ---------------------------------------------------------------- 想定路径（configs/想定库/ 归档）
def _scen_path(name: str) -> str:
    safe = name.strip().replace("/", "_").replace("\\", "_") or "demo_scene"
    p_root = os.path.join(CONFIG_DIR, safe + ".yaml")
    if os.path.isfile(p_root):
        return p_root                      # 兼容旧想定：还在 configs/ 根下
    return os.path.join(SCEN_DIR, safe + ".yaml")   # 界面保存的默认进 想定库/ 子目录


# ---------------------------------------------------------------- 地图瓦片缓存
def _tile_path(z: int, x: int, y: int) -> str:
    return os.path.join(TILE_DIR, str(z), str(x), f"{y}.png")


def _tile_fetch(z: int, x: int, y: int) -> str:
    """下载一块高德瓦片进缓存。返回 'cached'(已存在) / 'ok'(新下载) / 'fail'。"""
    fp = _tile_path(z, x, y)
    if os.path.isfile(fp):
        return "cached"
    # 失败短时记忆：网络抖动/高德抽风时，同一块别反复等（否则一屏地图要卡十几秒）
    key = (z, x, y)
    bad = _TILE_FAIL.get(key)
    if bad and time.time() - bad < 90:
        return "fail"
    url = ("https://webrd0" + str(1 + (x + y) % 4) +
           ".is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8" +
           f"&x={x}&y={y}&z={z}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=4).read()
        if len(data) < 500:            # 占位图/空图
            _TILE_FAIL[key] = time.time()
            return "fail"
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "wb") as f:
            f.write(data)
        _TILE_FAIL.pop(key, None)
        return "ok"
    except Exception:
        _TILE_FAIL[key] = time.time()
        return "fail"


def _deg2tile(lon: float, lat: float, z: int):
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(max(-85.05, min(85.05, lat)))
    y = int((1.0 - math.log(math.tan(lat_r) + 1 / math.cos(lat_r)) / math.pi) / 2 * n)
    return x, y


def _prefetch_area(lon: float, lat: float, area_km: float):
    """按当前想定中心+范围，自适应选缩放级（总块数 ≤ 5000），多线程下载。"""
    d_lat = (area_km / 2) / 111.32
    d_lon = d_lat / max(0.3, math.cos(lat * math.pi / 180))
    zooms, total, jobs = [], 0, []
    for z in range(6, 18):
        x0, y0 = _deg2tile(lon - d_lon, lat + d_lat, z)
        x1, y1 = _deg2tile(lon + d_lon, lat - d_lat, z)
        cnt = (abs(x1 - x0) + 1) * (abs(y1 - y0) + 1)
        if total + cnt > 5000:
            break
        total += cnt
        zooms.append(z)
        for x in range(min(x0, x1), max(x0, x1) + 1):
            for y in range(min(y0, y1), max(y0, y1) + 1):
                jobs.append((z, x, y))
    ok = cached = fail = 0
    with ThreadPoolExecutor(max_workers=16) as ex:
        for r in ex.map(lambda j: _tile_fetch(*j), jobs):
            if r == "ok":
                ok += 1
            elif r == "cached":
                cached += 1
            else:
                fail += 1
    return zooms, ok, cached, fail


def _tile_cache_stats():
    n, size = 0, 0
    for dirpath, _, fns in os.walk(TILE_DIR):
        for fn in fns:
            n += 1
            try:
                size += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass
    return n, round(size / 1048576, 1)


def _library_add(obj: dict) -> dict:
    global MLIB
    key = str(obj.get("key", "")).strip()
    model = str(obj.get("model", "")).strip()
    kind = obj.get("kind", "")
    if not key or not model:
        return {"ok": False, "msg": "库键和型号名称必须填写"}
    if not all(c.isalnum() or c == "_" for c in key):
        return {"ok": False, "msg": "库键只能用英文/数字/下划线"}
    if key in MLIB:
        return {"ok": False, "msg": f"库键 {key} 已存在（内置或已新增）"}
    if kind not in ("active_radar", "passive_radar", "optical", "acoustic"):
        return {"ok": False, "msg": "类型不合法"}
    USER_LIB[key] = {
        "kind": kind, "model": model,
        "summary": str(obj.get("summary", "界面手工新增型号")),
        "source": str(obj.get("source", "界面录入（待核实）")),
        "directional": bool(obj.get("directional", False)),
        "perf": {
            "range_km": float(obj.get("range_km", 10)),
            "fov_az_deg": float(obj.get("fov_az_deg", 360)),
            "fov_el_deg": float(obj.get("fov_el_deg", 45)),
            "sigma_az_deg": float(obj.get("sigma_az_deg", 0.4)),
            "sigma_el_deg": float(obj.get("sigma_el_deg", 0.4)),
            "sigma_range_m": float(obj.get("sigma_range_m", 5)),
            "alt_sigma_scale": 3.0, "pd_max": 0.9, "pd_min": 0.2,
            "pfa": 1e-4, "update_hz": float(obj.get("update_hz", 1)),
        },
    }
    try:
        with open(USER_LIB_PATH, "w", encoding="utf-8") as f:
            json.dump(USER_LIB, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {"ok": False, "msg": f"写入失败：{e}"}
    MLIB = _merged_library()
    return {"ok": True, "msg": f"已新增 {model}"}


def _library_del(key: str) -> dict:
    global MLIB
    key = key.strip()
    if key not in USER_LIB:
        return {"ok": False, "msg": "只能删除界面上新增的自定义型号"}
    del USER_LIB[key]
    try:
        with open(USER_LIB_PATH, "w", encoding="utf-8") as f:
            json.dump(USER_LIB, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {"ok": False, "msg": f"写入失败：{e}"}
    MLIB = _merged_library()
    return {"ok": True, "msg": f"已删除 {key}"}


# ---------------------------------------------------------------- HTTP 服务
class Handler(BaseHTTPRequestHandler):
    # 长连接：一屏地图要二三十块瓦片，复用 TCP 比每次握手快很多
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra=None,
              cache: str = "no-cache"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        # 本请求里排队的 Set-Cookie（登录成功 / 退出时用）
        for c in (getattr(self, "_cookies", []) or []):
            self.send_header("Set-Cookie", c)
        self._cookies = []
        for h in (extra or []):
            k, _, v = h.partition(":")
            self.send_header(k.strip(), v.strip())
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    # ------------------------------------------------ 会话与静态文件
    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _user(self):
        return auth.get_session(self._cookie("sg_sid"))

    def _set_cookie(self, key: str, val: str, days: int = 7, delete: bool = False):
        c = f"{key}={val}; Path=/; HttpOnly; SameSite=Lax"
        c += "; Max-Age=0" if delete else f"; Max-Age={days * 86400}"
        self._cookies = getattr(self, "_cookies", []) + [c]

    def _redirect(self, to: str):
        self._send(302, b"", "text/html; charset=utf-8",
                   extra=[f"Location: {to}"])

    def _page(self, name: str):
        self._send(200, _web(name).encode("utf-8"), "text/html; charset=utf-8")

    def _serve_web(self, rel: str):
        """gui/web/ 下的静态资源（css/js/图片），防止 ../ 越界。"""
        rel = rel.replace("\\", "/").lstrip("/")
        fp = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not fp.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(fp):
            return self._send(404, b"not found", "text/plain")
        ext = fp.rsplit(".", 1)[-1].lower()
        ctype = {"css": "text/css; charset=utf-8", "js": "application/javascript; charset=utf-8",
                 "html": "text/html; charset=utf-8", "svg": "image/svg+xml",
                 "png": "image/png", "jpg": "image/jpeg", "ico": "image/x-icon"}.get(
                     ext, "application/octet-stream")
        with open(fp, "rb") as f:
            self._send(200, f.read(), ctype)

    def _serve_cesium(self, rel: str) -> bool:
        """Serve the existing Cesium distribution without exposing other paths."""
        rel = rel.replace("\\", "/")
        # Keep the project copy of the application page so its API calls stay
        # same-origin on whichever GUI port is in use.  The large Cesium build,
        # terrain and model assets remain served from the installed distribution.
        if rel.lower() == "apps/situation3d.html":
            local_page = os.path.join(WEB_DIR, "cesium", "Situation3D.html")
            if os.path.isfile(local_page):
                with open(local_page, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
                return True
        root = os.path.abspath(CESIUM_ROOT)
        fp = os.path.abspath(os.path.join(root, rel))
        if not fp.startswith(root + os.sep) or not os.path.isfile(fp):
            return False
        ext = os.path.splitext(fp)[1].lower()
        cache = "no-cache" if ext in (".html", ".json") else "public, max-age=86400"
        with open(fp, "rb") as f:
            self._send(200, f.read(), CESIUM_TYPES.get(ext, "application/octet-stream"),
                       cache=cache)
        return True

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        public_api = {"/api/me", "/api/roles", "/api/username"}
        if path.startswith("/api/") and path not in public_api and not self._user():
            return self._json({"ok": False, "msg": "登录状态已失效，请重新登录"}, 401)
        if (path in ("/portal", "/mini", "/physical", "/perception", "/decision", "/results", "/cesium", "/cesium/")
                or path.startswith("/cesium/")) and not self._user():
            return self._redirect("/login?next=" + path)
        if path in ("/", "/index.html"):
            if not self._user():
                # 带上 next，登录完直接落回这里，不用再点一次
                return self._redirect("/login?next=/")
            self._redirect("/portal")
        elif path in ("/portal", "/mini"):
            # 三个世界共用同一登录会话。
            self._page("portal.html")
        elif path == "/physical":
            self._page("physical.html")
        elif path == "/perception":
            self._page("console.html")
        elif path == "/decision":
            self._page("decision.html")
        elif path == "/ue":
            if not self._user():
                return self._redirect("/login?next=/ue")
            self._page("ue_optics.html")
        elif path == "/ue-overview":
            if not self._user():
                return self._redirect("/login?next=/ue-overview")
            self._page("ue_overview.html")
        elif path == "/results":
            fp = os.path.join(HERE, "static", "results.html")
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            else:
                self._send(404, b"results page missing", "text/plain")
        elif path == "/login":
            if self._user():
                return self._redirect("/portal")
            self._page("login.html")
        elif path == "/register":
            self._page("register.html")
        elif path == "/logout":
            auth.drop_session(self._cookie("sg_sid"))
            self._set_cookie("sg_sid", "", delete=True)
            return self._redirect("/login")
        elif path.startswith("/web/"):
            self._serve_web(path[len("/web/"):])
        elif path == "/api/me":
            u = self._user()
            self._json({"ok": bool(u), "user": u})
        elif path == "/api/roles":
            # 用户类型列表：登录页/注册页的下拉从这里取，加角色只改 auth.ROLE_META
            self._json({"ok": True, "roles": [
                {"key": k, "cn": v["cn"], "desc": v.get("desc", ""),
                 "prefix": v.get("prefix", "U"), "ui": v.get("ui", k)}
                for k, v in auth.ROLE_META.items()]})
        elif path == "/api/username":
            from urllib.parse import parse_qs
            role = (parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
                    .get("role", ["police"])[0])
            if role not in auth.ROLES:
                return self._json({"ok": False, "msg": "用户类型不正确"})
            self._json({"ok": True, "username": auth.gen_username(role),
                        "role_cn": auth.ROLES[role]})
        elif self.path.startswith("/static/"):
            # 本地静态资源（Leaflet 等），避免依赖外网 CDN
            fn = os.path.basename(self.path)
            fp = os.path.join(HERE, "static", fn)
            ctype = {"js": "application/javascript", "css": "text/css",
                     "png": "image/png", "gif": "image/gif"}.get(fn.rsplit(".", 1)[-1], "application/octet-stream")
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    self._send(200, f.read(), ctype)
            else:
                self._send(404, b"not found", "text/plain")
        elif self.path.startswith("/tiles/"):
            # 地图瓦片本地代理：有缓存读硬盘，没缓存抓取后存盘（预加载，老师 10-29）
            try:
                _, _, z, x, yfn = self.path.split("/", 4)
                z, x, y = int(z), int(x), int(yfn.split(".")[0])
                fp = _tile_path(z, x, y)
                if not os.path.isfile(fp):
                    if _tile_fetch(z, x, y) == "fail":
                        return self._send(404, b"tile unavailable", "text/plain")
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "image/png",
                               cache="public, max-age=604800")
            except Exception:
                self._send(404, b"bad tile request", "text/plain")
        elif self.path == "/api/library":
            self._json({"version": LIB_VERSION, "library": MLIB,
                        "algorithms": ALGORITHMS, "fusion": FUSION_ALGORITHMS})
        elif self.path == "/api/scenarios":
            names = set()
            for d in (CONFIG_DIR, SCEN_DIR):
                if os.path.isdir(d):
                    names.update(f[:-5] for f in os.listdir(d)
                                 if f.endswith((".yaml", ".yml"))
                                 and not f.startswith("_"))
            self._json({"scenarios": sorted(names), "python": PYEXE})
        elif self.path == "/api/target_library":
            self._json({"targets": _load_user_targets()})
        elif self.path == "/api/tile_cache":
            n, mb = _tile_cache_stats()
            self._json({"count": n, "mb": mb})
        elif path == "/api/ue/status":
            if not self._user():
                return self._json({"ok": False, "msg": "登录状态已失效"}, 401)
            self._json(_ue_read_status())
        elif path == "/api/ue/log":
            if not self._user():
                return self._json({"ok": False, "msg": "登录状态已失效"}, 401)
            self._send(200, _ue_log_tail().encode("utf-8"),
                       "text/plain; charset=utf-8", cache="no-store")
        elif path.startswith("/api/ue/frame/"):
            if not self._user():
                return self._send(401, b"login required", "text/plain")
            match = re.fullmatch(
                r"/api/ue/frame/([0-9A-Za-z_-]+)/(visible|infrared|top|north|east|south)\.jpg", path)
            if not match:
                return self._send(404, b"not found", "text/plain")
            token, channel = match.groups()
            root = os.path.abspath(os.path.join(ROOT, "output", "ue_gui_live"))
            frame = os.path.abspath(os.path.join(root, f"sensor_{token}", f"{channel}.jpg"))
            if not frame.startswith(root + os.sep) or not os.path.isfile(frame):
                return self._send(404, b"frame not ready", "text/plain", cache="no-store")
            try:
                with open(frame, "rb") as handle:
                    body = handle.read()
                self._send(200, body, "image/jpeg", cache="no-store")
            except OSError:
                self._send(404, b"frame not ready", "text/plain", cache="no-store")
        elif path == "/api/situation/modalities":
            self._json(_situation_modalities())
        elif path == "/api/situation/cesium":
            from urllib.parse import parse_qs
            query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            self._json(_situation_cesium((query.get("scene") or [None])[0]))
        elif path == "/api/situation/pursuit":
            self._json(_situation_pursuit())
        elif path.startswith("/api/situation/fig/"):
            name = os.path.basename(path)
            fp = None
            for directory in (SITUATION_FIGS, MODALITY_FIGS):
                candidate = os.path.join(directory, name)
                if os.path.isfile(candidate):
                    fp = candidate
                    break
            if fp:
                with open(fp, "rb") as f:
                    self._send(200, f.read(), "image/png", cache="no-store")
            else:
                self._send(404, b"not found", "text/plain")
        elif path in ("/cesium", "/cesium/"):
            self._send(302, b"", "text/html; charset=utf-8",
                       extra=["Location: /cesium/Apps/Situation3D.html"])
        elif path.startswith("/cesium/"):
            if not self._serve_cesium(path[len("/cesium/"):]):
                self._send(404, b"not found", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            obj = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception as e:
            return self._json({"ok": False, "msg": f"请求解析失败：{e}"})

        # ---------------- 账号相关 ----------------
        if self.path == "/api/login":
            u = str(obj.get("username", "")).strip()
            p = str(obj.get("password", ""))
            role = str(obj.get("role", "") or "")
            user = auth.verify(u, p)
            if not user:
                return self._json({"ok": False, "msg": "账号或密码不正确"})
            if role and user["role"] != role:
                return self._json({"ok": False,
                                   "msg": f"该账号属于「{user['role_cn']}」，请切换用户类型后再登录"})
            self._set_cookie("sg_sid", auth.new_session(user["id"]))
            return self._json({"ok": True, "user": user})

        if self.path == "/api/register":
            res = auth.create_user(
                str(obj.get("username", "")).strip(),
                str(obj.get("password", "")),
                str(obj.get("role", "police")),
                str(obj.get("display_name", "")),
                str(obj.get("unit", "")))
            return self._json(res)

        if self.path == "/api/logout":
            auth.drop_session(self._cookie("sg_sid"))
            self._set_cookie("sg_sid", "", delete=True)
            return self._json({"ok": True})

        # All application APIs share the same session, including reads.
        if self.path.split("?", 1)[0].startswith("/api/") and not self._user():
            return self._json({"ok": False, "msg": "登录状态已失效，请重新登录"}, 401)

        if self.path == "/api/ue/start":
            try:
                return self._json(_ue_start_runtime(obj))
            except Exception as e:
                return self._json({"ok": False, "msg": f"UE 启动失败：{e}"})

        if self.path == "/api/ue/start-active":
            try:
                return self._json(_ue_start_active_situation())
            except Exception as e:
                return self._json({"ok": False, "msg": f"当前想定 UE 启动失败：{e}"})

        if self.path.split("?", 1)[0] == "/api/situation/pursuit/run":
            try:
                target_id = obj.get("target_id")
                target_id = int(target_id) if target_id not in (None, "") else None
                return self._json(_run_situation_pursuit(target_id))
            except (TypeError, ValueError):
                return self._json({"ok": False, "msg": "目标编号必须是整数。"})
            except Exception as e:
                return self._json({"ok": False, "msg": f"围捕推演失败：{e}"})

        if self.path == "/api/ue/sync":
            try:
                return self._json(_ue_sync_scene(obj))
            except Exception as e:
                return self._json({"ok": False, "msg": f"UE 同步失败：{e}"})

        if self.path == "/api/ue/physical/view":
            return self._json(_ue_physical_view(obj))

        if self.path == "/api/ue/physical/capture":
            return self._json(_ue_physical_capture())

        if self.path == "/api/ue/stop":
            with UE_RUNTIME_LOCK:
                return self._json(_ue_stop_runtime())

        if self.path == "/api/ue/overview/zoom":
            return self._json(_ue_zoom_overview(obj))

        if self.path == "/api/ue/overview/pan":
            return self._json(_ue_overview_pan(obj))

        if self.path == "/api/check":
            errs, notes = _check_scene(obj)
            if errs:
                return self._json({"ok": False, "msg": "\n".join("❌ " + e for e in errs)
                                   + ("\n\n" + "\n".join(notes) if notes else "")})
            return self._json({"ok": True, "msg": "结构没问题。\n" + ("\n".join(notes) if notes else "（无提示）")})

        if self.path == "/api/load":
            name = str(obj.get("name") or "").strip()
            path = _scen_path(name)
            if not name or not os.path.isfile(path):
                return self._json({"ok": False, "msg": f"找不到想定：{name}"})
            try:
                data = _load_yaml_file(path)
                scene = data.get("scene", data)
                batch = str(scene.get("batch", "0"))
                sim_dir = os.path.join(ROOT, "output", name, batch)
                scene_json = os.path.join(sim_dir, "scene_config.json")
                _set_active_situation(name, batch, scene_json=scene_json,
                                      sim_dir=sim_dir, status="loaded")
                return self._json({"ok": True, "scene": scene})
            except Exception as e:
                return self._json({"ok": False,
                                   "msg": f"想定「{name}」解析失败：{e}"})

        if self.path == "/api/save" or self.path == "/api/export":
            sc = obj.get("scene", obj)
            name = str(sc.get("projectname") or "demo_scene").strip() or "demo_scene"
            os.makedirs(CONFIG_DIR, exist_ok=True)
            os.makedirs(SCEN_DIR, exist_ok=True)
            yaml_path = _scen_path(name)
            out_dir = os.path.join(ROOT, "output", name, str(sc.get("batch", "0")))
            os.makedirs(out_dir, exist_ok=True)
            # simStart.json is generated by the simulator and is consumed by
            # the fusion adapter. Keep the editable GUI configuration separate.
            json_path = os.path.join(out_dir, "scene_config.json")
            with open(yaml_path, "w", encoding="utf-8") as f:
                f.write(f"# 由 gui/app.py 生成 —— 想定（scenario）：编辑与运行分离\n"
                        f"# 库表：gui/sensor_library.py（性能固定，版本 {LIB_VERSION}）\n"
                        f"# 用法：python examples/demo_mock.py configs/{name}.yaml\n")
                f.write(_to_yaml(obj) + "\n")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
            _set_active_situation(name, str(sc.get("batch", "0")),
                                  scene_json=json_path, sim_dir=out_dir,
                                  status="saved")
            errs, notes = _check_scene(obj)

            if self.path == "/api/export":
                return self._json({"ok": True, "path": json_path})
            return self._json({"ok": True,
                               "msg": f"已保存想定「{name}」",
                               "yaml_path": yaml_path, "json_path": json_path,
                               "notes": (["⚠️ " + e for e in errs] if errs else []) + notes})

        if self.path == "/api/run":
            # 两段式：运行 = 运行已保存的想定，不接受运行时改配置
            name = str(obj.get("name") or "").strip() or "demo_scene"
            yaml_path = _scen_path(name)
            if not os.path.isfile(yaml_path):
                return self._json({"ok": False,
                                   "tail": f"想定「{name}」还没有保存。请先点「💾 保存想定」再运行。"})
            if not PYEXE_READY:
                return self._json({"ok": False,
                                   "tail": ("运行环境缺少必需依赖 numpy 或 PyYAML。"
                                            f"当前解释器：{PYEXE}。请安装 requirements.txt 中的核心依赖，"
                                            "或设置 SIMGEN_PYTHON 指向已安装依赖的 Python。")})
            saved = _load_yaml_file(yaml_path)
            saved_scene = saved.get("scene", saved)
            batch = str(saved_scene.get("batch", "0"))
            out_dir = os.path.join(ROOT, "output", name, batch)
            os.makedirs(out_dir, exist_ok=True)
            scene_json = os.path.join(out_dir, "scene_config.json")
            with open(scene_json, "w", encoding="utf-8") as f:
                json.dump(saved, f, ensure_ascii=False, indent=2)
            _set_active_situation(name, batch, scene_json=scene_json,
                                  sim_dir=out_dir, status="running")
            try:
                yaml_rel = os.path.relpath(yaml_path, ROOT)   # 兼容 configs/ 与 configs/想定库/
                p = subprocess.run([PYEXE, os.path.join("examples", "demo_mock.py"), yaml_rel],
                                   cwd=ROOT, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=900)
                tail = "\n".join((p.stdout or "").splitlines()[-25:])
                if p.stderr:
                    tail += "\n--- stderr ---\n" + "\n".join(p.stderr.splitlines()[-10:])
                sim_dir = _latest_sim_dir(name) or out_dir
                rep_path = os.path.join(sim_dir, "logs", "validate_report.json")
                if os.path.isfile(rep_path):
                    with open(rep_path, "r", encoding="utf-8") as f:
                        rep = json.load(f)
                    nmsg = rep.get("checked", rep.get("total", 0))
                    tail += f"\n\n[接口自检] 通过 {rep.get('passed','?')} / 检查 {nmsg}，失败 {rep.get('failed','?')}  ← 必须为 0"
                tail += f"\n\n产出目录：{sim_dir}"
                if p.returncode != 0:
                    _set_active_situation(name, batch, scene_json=scene_json,
                                          sim_dir=sim_dir, status="error",
                                          error="数据生成失败")
                    return self._json({"ok": False, "tail": tail})

                fusion_ok, fusion_tail = _run_scene_fusion(sim_dir, scene_json)
                tail += "\n\n[态势融合]\n" + fusion_tail
                if not fusion_ok:
                    _set_active_situation(name, batch, scene_json=scene_json,
                                          sim_dir=sim_dir, status="error",
                                          error="态势融合失败")
                    return self._json({"ok": False, "tail": tail})
                archived, result = _archive_situation_result(
                    name, batch, sim_dir, scene_json)
                if not archived:
                    _set_active_situation(name, batch, scene_json=scene_json,
                                          sim_dir=sim_dir, status="error", error=result)
                    return self._json({"ok": False, "tail": tail + "\n\n" + result})
                tail += f"\n\nCesium 已同步当前想定：{result}"
                return self._json({"ok": True, "tail": tail,
                                   "scene_name": name})
            except subprocess.TimeoutExpired:
                _set_active_situation(name, batch, scene_json=scene_json,
                                      sim_dir=out_dir, status="error",
                                      error="数据生成超时")
                return self._json({"ok": False, "tail": "超时（>15分钟）"})
            except Exception as e:
                _set_active_situation(name, batch, scene_json=scene_json,
                                      sim_dir=out_dir, status="error", error=str(e))
                return self._json({"ok": False, "tail": f"启动失败：{e}\n请检查解释器：{PYEXE}"})

        if self.path == "/api/tile_prefetch":
            sc = obj.get("scene", obj) or {}
            try:
                lon = float(obj.get("lon", 116.397)); lat = float(obj.get("lat", 39.909))
                area = max(1.0, min(200.0, float(obj.get("area_km", 10))))
                zooms, ok, cached, fail = _prefetch_area(lon, lat, area)
                n, mb = _tile_cache_stats()
                return self._json({"ok": True, "zooms": zooms, "downloaded": ok,
                                   "cached": cached, "failed": fail,
                                   "cache_count": n, "cache_mb": mb})
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})

        if self.path == "/api/library_add":
            return self._json(_library_add(obj))

        if self.path == "/api/library_del":
            return self._json(_library_del(str(obj.get("key", ""))))

        if self.path == "/api/target_library_add":
            name = str(obj.get("name", "")).strip()
            preset = obj.get("preset") or {}
            if not name or not preset:
                return self._json({"ok": False, "msg": "名称或参数为空"})
            lib = _load_user_targets()
            lib[name] = preset
            try:
                _save_user_targets(lib)
            except Exception as e:
                return self._json({"ok": False, "msg": f"写入失败：{e}"})
            return self._json({"ok": True, "msg": f"已保存 {name}"})

        if self.path == "/api/target_library_del":
            name = str(obj.get("name", "")).strip()
            lib = _load_user_targets()
            lib.pop(name, None)
            try:
                _save_user_targets(lib)
            except Exception as e:
                return self._json({"ok": False, "msg": f"写入失败：{e}"})
            return self._json({"ok": True, "msg": f"已删除 {name}"})

        self._json({"ok": False, "msg": "未知接口"}, 404)


class _Server(ThreadingHTTPServer):
    """瓦片请求是突发性的（一屏 20-40 个），默认 backlog 只有 5，会被挤掉重连。"""
    daemon_threads = True
    request_queue_size = 128


def main():
    port = int(os.environ.get("SIMGEN_GUI_PORT", "8001"))
    srv = _Server(("127.0.0.1", port), Handler)
    print("=" * 66)
    print("  低空融合探测系统 · 想定编辑")
    print("=" * 66)
    print(f"  访问地址  : http://127.0.0.1:{port}  （先登录）")
    _dbi = auth.db_info()
    print(f"  账号库    : {_dbi['label']}（{_dbi['detail']}，{auth.count_users()} 个账号）")
    if _dbi.get("note"):
        print(f"              {_dbi['note']}")
    for a in DEMO_ACCOUNTS:
        print(f"  演示账号  : {a['username']} / {a['pwd']}（{auth.ROLES[a['role']]}，新建）")
    print(f"  仿真解释器: {PYEXE}")
    print(f"  想定目录  : {CONFIG_DIR}")
    print(f"  传感器库  : gui/sensor_library.py（{LIB_VERSION}）")
    print("  Ctrl+C 退出")
    print("=" * 66)
    if os.environ.get("SIMGEN_GUI_NOBROWSER") != "1":
        # 登录后三个世界使用同一门户。
        threading.Timer(1.0, lambda: webbrowser.open(
            f"http://127.0.0.1:{port}/portal")).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")


if __name__ == "__main__":
    main()
