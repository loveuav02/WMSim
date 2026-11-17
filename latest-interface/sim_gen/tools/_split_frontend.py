# -*- coding: utf-8 -*-
"""把 gui/app.py 里内嵌的 PAGE 拆成 gui/web/ 下的独立前端文件（一次性工具）。

产出：
  gui/web/console.html
  gui/web/assets/console.css
  gui/web/assets/console.js
并把 app.py 的 PAGE 常量替换为读文件函数。
"""
import io
import os
import re
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "gui", "app.py")
WEB = os.path.join(ROOT, "gui", "web")
ASSETS = os.path.join(WEB, "assets")

src = io.open(APP, encoding="utf-8").read()

# ---- 取出 PAGE 内容 ----
marker = 'PAGE = r"""'
a = src.index(marker)
end = src.index('\n"""', a)
page = src[a + len(marker):end]

# ---- 切 head / body / css / js ----
i_style = page.index("<style>")
j_style = page.index("</style>")
css = page[i_style + len("<style>"):j_style]

# 内联脚本（区别于 <script src=...>）
i_js = page.index("<script>\n")
j_js = page.index("</script>", i_js)
js = page[i_js + len("<script>"):j_js]

body_open = page.index("<body>")
body_close = page.index("</body>")
body = page[body_open + len("<body>"):body_close]

# 两个 script 标签都在 body 末尾，直接截掉，稍后统一在页面底部引入
body = page[body_open + len("<body>"): page.index('<script src="/static/leaflet.min.js">')]

# ---- CSS：字号改为变量 ----
css = css.replace('font:14px/1.6 "Microsoft YaHei",system-ui,sans-serif;',
                  'font-family:"Microsoft YaHei",system-ui,sans-serif;font-size:var(--fs-base);line-height:1.6;')
css = css.replace('font:12px/1.5 Consolas,monospace;',
                  'font-family:Consolas,monospace;font-size:var(--fs-sm);line-height:1.55;')
css = css.replace('font:11.5px/1.5 Consolas,monospace;',
                  'font-family:Consolas,monospace;font-size:var(--fs-xs);line-height:1.5;')

fs_map = {
    "10.5px": "--fs-xxs", "11px": "--fs-xs", "11.5px": "--fs-xs",
    "12px": "--fs-sm", "12.5px": "--fs-sm", "13px": "--fs-base",
    "13.5px": "--fs-base", "14px": "--fs-base", "15px": "--fs-md",
    "16px": "--fs-lg", "17px": "--fs-xl",
}
for px, var in fs_map.items():
    css = css.replace("font-size:" + px, "font-size:var(" + var + ")")

css = css.strip("\n")

# ---- 写出 ----
os.makedirs(ASSETS, exist_ok=True)
io.open(os.path.join(ASSETS, "console.css"), "w", encoding="utf-8").write(css + "\n")
io.open(os.path.join(ASSETS, "console.js"), "w", encoding="utf-8").write(js.strip("\n") + "\n")

console = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>低空探测推演平台</title>
<link rel="stylesheet" href="/static/leaflet.css">
<link rel="stylesheet" href="/web/assets/theme.css">
<link rel="stylesheet" href="/web/assets/console.css">
</head>
<body>
%s
<script src="/static/leaflet.min.js"></script>
<script src="/web/assets/console.js"></script>
</body>
</html>
""" % body.strip("\n")
io.open(os.path.join(WEB, "console.html"), "w", encoding="utf-8").write(console)

# ---- 改 app.py：PAGE -> 读文件 ----
new_head = '''WEB_DIR = os.path.join(HERE, "web")


def _web(name: str) -> str:
    """读 gui/web/ 下的页面（前端与后端分离，方便直接改样式）。"""
    with open(os.path.join(WEB_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


'''
src = src[:a] + new_head + src[end + len('\n"""') + 1:]
io.open(APP, "w", encoding="utf-8").write(src)
print("console.html %d 字节 / console.css %d / console.js %d" % (len(console), len(css), len(js)))
