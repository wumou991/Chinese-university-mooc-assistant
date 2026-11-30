# -*- coding: utf-8 -*-
"""生成应用图标：蓝色渐变圆角 + 白色学士帽 + 闪电。输出 icon.ico / icon.png。"""
from PIL import Image, ImageDraw

S = 512

# ---- 渐变背景 ----
bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(bg)
top = (0x4F, 0x7C, 0xFF)      # 主色
bottom = (0x2E, 0x5B, 0xF0)    # 深一点的蓝
for y in range(S):
    t = y / S
    r = int(top[0] + (bottom[0] - top[0]) * t)
    g = int(top[1] + (bottom[1] - top[1]) * t)
    b = int(top[2] + (bottom[2] - top[2]) * t)
    d.line([(0, y), (S, y)], fill=(r, g, b, 255))

# ---- 圆角遮罩 ----
mask = Image.new("L", (S, S), 0)
md = ImageDraw.Draw(mask)
md.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
bg.putalpha(mask)

# ---- 白色学士帽 ----
d = ImageDraw.Draw(bg)
W = (255, 255, 255, 255)

# 帽板（菱形）
d.polygon([(0.50*S, 0.155*S), (0.755*S, 0.335*S), (0.50*S, 0.515*S), (0.245*S, 0.335*S)], fill=W)
# 帽身（梯形，顶边与帽板下缘对齐）
d.polygon([(0.395*S, 0.44*S), (0.605*S, 0.44*S), (0.645*S, 0.735*S), (0.355*S, 0.735*S)], fill=W)
# 帽顶圆扣
d.ellipse([0.465*S, 0.30*S, 0.535*S, 0.37*S], fill=(0x3B, 0x63, 0xE0, 255))
# 流苏：从右角垂下
d.line([(0.755*S, 0.335*S), (0.845*S, 0.565*S)], fill=W, width=int(S*0.028))
d.ellipse([0.815*S, 0.565*S, 0.875*S, 0.625*S], fill=W)

# ---- 帽身中间的小闪电（象征自动/快速）----
bolt = (0xFF, 0xD8, 0x4A, 255)
d.polygon([(0.545*S, 0.475*S), (0.455*S, 0.615*S), (0.515*S, 0.615*S),
           (0.485*S, 0.695*S), (0.585*S, 0.545*S), (0.525*S, 0.545*S)], fill=bolt)

img = bg

img.save(r"C:\Users\吴昱颉\Documents\deepseek-harness\default-workspace\mooc-gui\icon.png")
img.save(r"C:\Users\吴昱颉\Documents\deepseek-harness\default-workspace\mooc-gui\icon.ico",
         sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("图标已生成")
