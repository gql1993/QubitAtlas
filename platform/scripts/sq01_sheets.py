"""Common vector drawing commands for two A3 review sheets in PDF and editable CAD."""

from __future__ import annotations

import math
import os
from pathlib import Path

import ezdxf
import gdstk
import pypdfium2 as pdfium
from ezdxf.enums import TextEntityAlignment
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

if __package__:
    from .sq01_geometry import PENS, STATUS
else:
    from sq01_geometry import PENS, STATUS

INK = "#152F49"
MUTED = "#4D6379"
FAINT = "#ADBBC7"
TEAL = "#00796E"
OCHRE = "#A55112"
ACCENT = "#165F8C"


def _fonts(font_dir):
    base = Path(font_dir) if font_dir else Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    for name, filename in [("ZH", "Deng.ttf"), ("ZB", "Dengb.ttf"), ("EN", "arialbd.ttf")]:
        pdfmetrics.registerFont(TTFont(name, str(base / filename)))


class Paper:
    """One drawing description. PDF uses physical millimetres, DXF lays both sheets side by side."""
    def __init__(self, pdf):
        self.c = Canvas(str(pdf), pagesize=(420*mm, 297*mm), invariant=1, pageCompression=1)
        self.c.setTitle("SQ-01 单比特芯片 | 平面补绘与测量依据 | A01")
        self.c.setAuthor("QubitAtlas")
        self.doc = ezdxf.new("R2013", setup=True, units=ezdxf.units.MM)
        self.doc.styles.add("SQ_ZH", font="simhei.ttf")
        for layer in ("BORDER", "ANNOTATION", "LEADERS", "CIRCUIT", "LEGEND"):
            self.doc.layers.add(layer)
        self.msp = self.doc.modelspace()
        self.dx = 0
        self.block = "BORDER"

    def attrs(self, color):
        return {"layer": self.block, "true_color": int(color[1:], 16)}

    def line(self, points, color=INK, width=.28):
        path = self.c.beginPath()
        path.moveTo(points[0][0]*mm, points[0][1]*mm)
        for u, v in points[1:]:
            path.lineTo(u*mm, v*mm)
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(width*mm)
        self.c.drawPath(path)
        self.msp.add_lwpolyline([(u+self.dx, v) for u, v in points],
                                dxfattribs={**self.attrs(color), "lineweight": min((13, 18, 25, 30, 35, 50, 70),
                                              key=lambda n: abs(n-width*100))})

    def segment(self, x, y, u, v, color=INK, width=.28):
        self.line([(x, y), (u, v)], color, width)

    def rect(self, x, y, w, h, color=INK, width=.28):
        self.line([(x,y), (x+w,y), (x+w,y+h), (x,y+h), (x,y)], color, width)

    def fill(self, points, color):
        path = self.c.beginPath()
        path.moveTo(points[0][0]*mm, points[0][1]*mm)
        for u, v in points[1:]:
            path.lineTo(u*mm, v*mm)
        path.close()
        self.c.setFillColor(HexColor(color))
        self.c.drawPath(path, fill=1, stroke=0)
        hatch = self.msp.add_hatch(dxfattribs=self.attrs(color))
        hatch.paths.add_polyline_path([(u+self.dx, v) for u, v in points], is_closed=True)

    def dot(self, x, y, r=.67, color=INK):
        self.fill([(x+r*math.cos(t*math.pi/12), y+r*math.sin(t*math.pi/12)) for t in range(24)], color)

    def text(self, x, y, s, size=3.4, color=INK, font="ZH", align="l", angle=0):
        s = str(s)
        width = pdfmetrics.stringWidth(s, font, size)
        left = {"l": 0, "m": -width/2, "r": -width}[align]
        self.c.saveState()
        self.c.translate(x*mm, y*mm)
        self.c.rotate(angle)
        self.c.setFillColor(HexColor(color))
        self.c.setFont(font, size*mm)
        self.c.drawString(left*mm, -size*.32*mm, s)
        self.c.restoreState()
        # SimHei lacks the Unicode micro sign in some releases. Use Greek mu in CAD.
        txt = self.msp.add_text(s.replace("µ", "μ"), height=size*.75, rotation=angle,
                                dxfattribs={**self.attrs(color), "style": "SQ_ZH", "width": .9})
        txt.set_placement((x+self.dx, y), align={"m": TextEntityAlignment.MIDDLE_CENTER,
                          "l": TextEntityAlignment.MIDDLE_LEFT, "r": TextEntityAlignment.MIDDLE_RIGHT}[align])

    def heading(self, x, y, num, title, end):
        self.text(x, y, num, 4.0, TEAL, "EN")
        self.text(x+10, y, title, 4.5, INK, "ZB")
        self.segment(x, y-5.7, end, y-5.7, FAINT, .2)

    def base(self, n, name, scale):
        self.dx = (n-1)*442
        self.block = "BORDER"
        self.rect(6, 6, 408, 285, FAINT, .18)
        self.rect(8, 8, 404, 281, INK, .45)
        self.segment(8, 262, 412, 262, INK, .4)
        self.segment(8, 33, 412, 33, INK, .4)
        self.segment(17, 269, 17, 282, TEAL, 1.2)
        self.text(22, 280, "QUBITATLAS    /    SQ-01     +     SINGLE QUBIT", 2.8, TEAL, "EN")
        self.text(22, 271.5, name, 6.7, INK, "ZB")
        self.text(403, 279.5, STATUS, 4.6, OCHRE, "ZB", "r")
        self.text(403, 271, f"SQ01-A01-{n:02d}     /     DESIGN REVIEW     /     0{n}  OF  02", 3, MUTED, "EN", "r")
        for x in [218, 276, 315, 354]:
            self.segment(x, 8, x, 33, INK)
        bottom_fields = [(17, "图纸依据", "《原理图6.pdf》 第 1、2、3、4、10、11 页  /  《指标要求》 §6"),
                         (224, "图号", f"SQ01-A01-{n:02d}"), (282, "图幅  /  比例", scale),
                         (321, "版次  /  日期", "A01   2026-12-13"), (360, "工程复核", "待确认   /   未签发")]
        for x, title, value in bottom_fields:
            self.text(x, 25, title, 3.05, MUTED)
            self.text(x, 16.3, value, 3.7, INK, "ZB")
        self.block = "ANNOTATION"

    def end(self):
        self.c.showPage()

    def finish(self, dxf):
        self.c.save()
        self.doc.set_modelspace_vport(height=470, center=(431, 148))
        self.doc.saveas(dxf)
        check = ezdxf.readfile(dxf)
        report = check.audit()
        if report.errors or report.fixes:
            raise ValueError("评审 CAD 读回检查失败")


def _plan(p, model, cx, cy, factor, ox, oy, clip=None):
    page = p.block
    def project(x, y):
        return (cx+(x-ox)*factor/1000, cy+(y-oy)*factor/1000)
    for g in model["groups"]:
        p.block = g["cad_layer"]
        if p.block not in p.doc.layers:
            p.doc.layers.add(p.block)
        for pts in g["polygons"]:
            shapes = [pts]
            if clip:
                a, b, c, d = clip
                shapes = [poly.points for poly in gdstk.boolean(
                    gdstk.Polygon(pts), gdstk.rectangle((a, b), (c, d)), "and", precision=.001)]
            for shape in shapes:
                p.fill([project(u, v) for u, v in shape], PENS[g["key"]])
    p.block = page
    return project


def _dimension(p, x, y, u, v, label, turn=False):
    p.segment(x,y,u,v, MUTED,.22)
    for a, b in [(x,y), (u,v)]:
        p.segment(a-1.1,b-1.1,a+1.1,b+1.1,MUTED,.33)
    p.text((x+u)/2-(3 if turn else 0), (y+v)/2+(0 if turn else 3.6),
           label, 3.25, INK, "ZB", "m", 90 if turn else 0)


def overall(p, m):
    p.base(1, "单比特芯片平面布置", "A3    16 : 1")
    h = m["bbox"][1][1]
    yc = 142
    bottom, top = yc-h*.008, yc+h*.008
    x0, x1 = 33, 233
    draw = _plan(p, m, 133, yc, 16, 6250, h/2)
    p.block = "LEADERS"
    for x in [x0, x1]:
        p.segment(x,top+1.1,x,top+8,FAINT,.22)
    for y in [bottom, top]:
        p.segment(22,y,32,y,FAINT,.22)
    _dimension(p,x0,top+6,x1,top+6,"X    12.5 ± 0.1 mm    /    资料目标")
    _dimension(p,24,bottom,24,top,f"Y    {h/1000:g} mm    /    方形假设" if h==12500 else f"Y    {h/1000:g} mm    /    布局假设",True)
    for port in m["ports"]:
        x,y = draw(*port["xy"])
        left = port["xy"][0] < 6250
        p.text(x+(-6 if left else 6),y+10,port["name"],3.2,PENS[port["role"]],"EN","l" if left else "r")
    groups = {g["key"]: g for g in m["groups"]}
    for key in ("read", "q1", "r1", "squid", "gnd"):
        g = groups[key]
        x, y = draw(*g["label"])
        p.text(x,y,g["short"],3.8,PENS[key],"EN","m")
    for lab, x0_, y0_, x2, y2 in [
        ("Ct", 6370, (groups["r1"]["bbox"][1][1]+groups["read"]["polygons"][0][2][1])/2, 8580, 9750),
        ("Crq", 6400, (groups["r1"]["bbox"][0][1]+6660)/2, 8180, 6470),
        ("Cxy", (groups["xy"]["bbox"][1][0]+4480)/2, 5150, 3350, 6230)]:
        x,y = draw(x0_,y0_)
        u,v = draw(x2,y2)
        sign = 1 if u>x else -1
        p.dot(x,y,.52, INK)
        corner = (u-4*sign, v)
        bends = [(x, y+8)] if lab == "Cxy" else [(u-sign*12,y)]
        p.line([(x,y), *bends, corner,(u,v)], INK, .24)
        p.text(u+sign*1.8,v,lab,3.65,INK,"EN","l" if sign==1 else "r")
    # A dashed detail window and index point to the enlargement on sheet 2.
    a,b = draw(5330,1960)
    c,d = draw(7170,3540)
    for x,y,xx,yy in [(a,b,c,b),(c,b,c,d),(c,d,a,d),(a,d,a,b)]:
        n = int(math.hypot(xx-x,yy-y)/3)
        for i in range(n):
            p.segment(x+(xx-x)*i/n,y+(yy-y)*i/n,x+(xx-x)*(i+.6)/n,y+(yy-y)*(i+.6)/n, OCHRE, .25)
    p.line([(c,b),(c+6,b-6),(c+10,b-6)],OCHRE,.25)
    p.text(c+12,b-6,"详图 02",3.1,OCHRE,"ZB")
    p.text(39,bottom+7,"O  (0, 0)",2.7,MUTED,"EN")
    p.segment(183,bottom+7,215,bottom+7,INK,.7)
    for x in (183,199,215):
        p.segment(x,bottom+5.5,x,bottom+8.5,INK,.35)
    p.text(217,bottom+7,"2 mm",2.9,INK,"EN")
    p.block = "LEGEND"
    p.segment(245,40,245,255,FAINT,.25)
    p.heading(255,251,"01","逻辑图层与工程对象",403)
    p.text(255,239,"层号",3.1,MUTED,"ZB")
    p.text(281,239,"版图单元",3.1,MUTED,"ZB")
    p.text(319,239,"用途",3.1,MUTED,"ZB")
    p.text(403,239,"原图页",3.1,MUTED,"ZB","r")
    for i, g in enumerate(m["groups"]):
        y = 229-i*10
        p.segment(255,y+5,403,y+5,FAINT,.15)
        p.segment(255,y,261,y,PENS[g["key"]],1.85)
        p.text(265,y,g["layer"],3.25,INK,"EN")
        p.text(281,y,g["cell"],3.2,INK,"EN")
        p.text(319,y,g["title"],3.45)
        page = "外形假设" if g["key"]=="die" else " / ".join(map(str,g["pages"]))
        p.text(403,y,page,3.15,MUTED,"ZH","r")
    p.heading(255,123,"02","尺寸依据与使用限制",403)
    rows = [
        ("资料目标", "芯片宽度 12.5 ± 0.1 mm，厚度 430 ± 25 µm。"),
        ("补绘假设", "Y 向尺寸、岛形、蛇形走线、端点与间距由方案给定。"),
        ("耦合位置", "Ct、Crq、Cxy 为电容耦合示意，各处保留间隙。"),
        ("边界条件", "Z 为磁通控制预留。回流面、跨桥、封装和叠层待定。"),
        ("图层说明", "900–909 为逻辑分组，998 为端点文字，999 为警示。"),
    ]
    for i, (head, text) in enumerate(rows):
        y = 109-i*11
        p.text(255,y,head,3.25,TEAL,"ZB")
        p.text(276,y,text,3.25)
    p.segment(255,56,403,56,FAINT,.22)
    p.text(255,49,"本图仅供平面排布和接口讨论。未做电磁调谐或工艺核验。",3.6,OCHRE,"ZB")
    p.text(255,41,"坐标原点为左下角。X 向右，Y 向上。按实际尺寸打印可核对比例。",3.15,MUTED)
    p.end()


def circuit(p):
    """Redraw the reference equivalent circuit, distinct from the proposed metal geometry."""
    p.block = "CIRCUIT"
    seg, txt = p.segment, p.text
    def cap(x, y, key, name, vertical=True):
        color = PENS[key]
        if vertical:
            for dy in [-1.2, 1.2]:
                seg(x-4.4,y+dy,x+4.4,y+dy,color,.65)
            txt(x+6.3,y,name,3.3,color,"EN")
        else:
            for dx in [-1.2,1.2]:
                seg(x+dx,y-4.5,x+dx,y+4.5,color,.65)
            txt(x,y+7,name,3.3,color,"EN","m")
    # Feedline with capacitively coupled parallel tank.
    seg(241,232,385,232,PENS["read"],.68)
    for x, lab in [(241,"READ_IN"),(385,"READ_OUT")]:
        p.dot(x,232,1.2,PENS["read"])
        txt(x,238,lab,3.15,PENS["read"],"EN","m")
    p.dot(316,232,1, PENS["read"])
    seg(316,232,316,223.2)
    cap(316,222,"read","Ct")
    seg(316,220.8,316,213)
    p.line([(297,207),(297,213),(335,213),(335,201.2)],PENS["r1"],.42)
    p.line([(297,193),(297,187),(335,187),(335,198.8)],PENS["r1"],.42)
    cap(335,200,"r1","Cr")
    coil = [(297 + 2*math.sin(math.pi*(i%12)/12),207-14*i/48) for i in range(49)]
    p.line(coil,PENS["r1"],.45)
    txt(293,200,"Lr",3.3,PENS["r1"],"EN","r")
    txt(373,201,"R1",4,PENS["r1"],"EN","m")
    txt(373,194,"并联等效",3.05,MUTED,"ZH","m")
    seg(316,187,316,179.2)
    cap(316,178,"r1","Crq")
    seg(316,176.8,316,164)
    # Q1 capacitor, JJ-A and JJ-B return to the same reference node.
    seg(239,164,263.8,164,PENS["xy"],.46)
    cap(265,164,"xy","Cxy",False)
    txt(239,170,"XY",3.6,PENS["xy"],"EN")
    seg(266.2,164,342,164,PENS["q1"],.5)
    seg(291,132,342,132,INK,.48)
    for x, name in [(291,"J1"),(316,"J2")]:
        seg(x,164,x,152)
        seg(x,144,x,132)
        p.rect(x-4,144,8,8,PENS["squid"],.44)
        seg(x-4,144,x+4,152,PENS["squid"],.44)
        seg(x-4,152,x+4,144,PENS["squid"],.44)
        txt(x-6.2,148,name,3.3,PENS["squid"],"EN","r")
        p.dot(x,164,.85,PENS["q1"])
    seg(342,164,342,149.2)
    cap(342,148,"q1","CJ")
    seg(342,146.8,342,132)
    p.dot(316,132,.9)
    seg(316,132,316,125)
    for i in range(3):
        seg(311+i*1.7,125-i*1.6,321-i*1.7,125-i*1.6,INK,.4)
    txt(375,153,"Q1",4,PENS["q1"],"EN","m")
    txt(375,146,"双结与并联电容",3.05,MUTED,"ZH","m")
    txt(226,114,"据第 11 页等效电路补入第 4 页的 XY 驱动。图中元件符号不代表提取值。",3.05,MUTED)


def detail(p, m):
    p.base(2, "双结局部与测量接口", "A3    见分图")
    p.heading(17,251,"03","双结回路局部    /    80 : 1",211)
    p.heading(226,251,"04","读出与驱动等效电路    /    示意",403)
    p.segment(218,40,218,255,FAINT,.25)
    a,b,c,d = 5330,1960,7170,3540
    g = _plan(p,m,114,178,80,6250,2750,(a,b,c,d))
    p.block = "LEADERS"
    groups = {v["key"]: v for v in m["groups"]}
    p.rect(*g(a,b),(c-a)*.08,(d-b)*.08,FAINT,.22)
    p.text(114,235.4,"Q1",3.3,"#FFFFFF","EN","m")
    p.text(114,119.1,"GND",3,"#FFFFFF","EN","m")
    ra = m["parameters_um"]["loop_half_span_um"]
    for sign, key in [(-1,"jja"),(1,"jjb")]:
        x,y = g(6250+sign*ra,2820)
        dest = x-18
        height = y+14 if sign>0 else y-14
        # Ink for the locator symbols differs from the conductor stroke.
        half = m["parameters_um"]["junction_symbol_um"]*.04
        p.segment(x-half,y-half,x+half,y+half,"#FFFFFF",.46)
        p.segment(x-half,y+half,x+half,y-half,"#FFFFFF",.46)
        p.line([(x-half,y+sign*half),(dest+5,height),(dest,height)],INK,.25)
        p.text(dest-2,height,groups[key]["short"],3.6,PENS[key],"EN","r")
    p.text(114,184,"SQUID",3.4,PENS["squid"],"EN","m")
    p.text(114,176,"示意回路",3.05,MUTED,"ZH","m")
    zy = 143
    zx = g(groups["z"]["bbox"][0][0],2820)[0] + 3.52
    p.line([(zx,152),(zx-7,zy),(zx-11,zy)],PENS["z"])
    p.text(zx-13,zy,"Z 预留",3.25,PENS["z"],"ZB","r")
    p.segment(47,123,63,123,INK,.56)
    for x in (47,63):
        p.segment(x,121.8,x,124.2)
    p.text(55,128,"200 µm",2.9,MUTED,"EN","m")
    p.text(114,109.8,"叉号只标记结的位置。实际结面积、材料、重叠方向及 J1/J2 对应关系待定。",3.15,OCHRE,"ZB","m")
    circuit(p)
    p.block = "ANNOTATION"
    p.heading(17,97,"05","端口中心    /    补绘坐标，单位 µm",211)
    p.heading(226,97,"06","从图纸到模型",403)
    for x, name in [(17,"名称"),(63,"X"),(91,"Y"),(119,"原图依据"),(163,"工程端口")]:
        p.text(x,85,name,3.2,MUTED,"ZB")
    for i, port in enumerate(m["ports"]):
        y = 75-i*10
        p.segment(17,y+5,211,y+5,FAINT,.16)
        p.text(17,y,port["name"],3.25,PENS[port["role"]],"EN")
        p.text(63,y,port["xy"][0],3.3,INK,"EN")
        p.text(91,y,port["xy"][1],3.3,INK,"EN")
        p.text(119,y,"第 "+str(port["page"])+" 页",3.4)
        p.text(163,y,port["ref"].replace("PORT-CHIP-", "CHIP.").replace("-", "_") if port["ref"] else "待建 / 待核",3.25)
    rows = [
        ("01 / 02","低温 I–V 与室温四探针","核实样品、支路和偏置，再录入两结临界电流。"),
        ("03 / 11","谐振腔与色散读出","由独立测次或场求解确认谐振频率和耦合强度。"),
        ("04","Rabi 驱动","核对 XY 与 Z 通道。Z 的耦合方式和端点需确认。"),
        ("10 / 11","非谐性与量子岛","总岛电容需另行提取，不能直接代入单结电容。"),
    ]
    for i,(pg, name, desc) in enumerate(rows):
        y = 84-i*12
        p.text(226,y,pg,3.05,TEAL,"EN")
        p.text(246,y,name,3.35,INK,"ZB")
        p.text(293,y,desc,3.18)
    p.text(226,39,"本方案未指定实际金属层、端口参考面、阻抗或制程。不得用于制版或流片。",3.25,OCHRE,"ZB")
    p.end()


def make_sheets(model, pdf: Path, dxf: Path, font_dir=None):
    _fonts(font_dir)
    paper = Paper(pdf)
    overall(paper, model)
    detail(paper, model)
    paper.finish(dxf)
    with pdfium.PdfDocument(pdf) as doc:
        if len(doc) != 2:
            raise ValueError("评审图纸页数不符")
        for pg in doc:
            if abs(pg.get_width()/mm-420) > .1 or abs(pg.get_height()/mm-297) > .1:
                raise ValueError("A3 纸幅校验失败")
