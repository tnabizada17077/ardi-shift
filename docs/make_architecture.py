"""Draws docs/architecture.png (run: python docs/make_architecture.py)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1800, 1110
OUT = Path(__file__).parent / "architecture.png"
FONT_DIR = Path("C:/Windows/Fonts")


def font(size, bold=False):
    for name in (("arialbd.ttf" if bold else "arial.ttf"), ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")):
        for d in (FONT_DIR, Path("/usr/share/fonts/truetype/dejavu")):
            if (d / name).exists():
                return ImageFont.truetype(str(d / name), size)
    return ImageFont.load_default()


BLUE, DARK, GREY, LINE = "#1A73E8", "#1F2937", "#F5F6F8", "#9AA3AF"
RED, ORANGE, GREEN = "#D93025", "#E37400", "#188038"
img = Image.new("RGB", (W, H), "white")
d = ImageDraw.Draw(img)
F_T, F_H, F_B, F_S = font(40, True), font(26, True), font(21), font(18)


def box(x, y, w, h, title, lines=(), fill=GREY, outline=None, title_color=DARK):
    d.rounded_rectangle((x, y, x + w, y + h), radius=22, fill=fill, outline=outline, width=3 if outline else 0)
    d.text((x + 20, y + 14), title, font=F_H, fill=title_color)
    for i, ln in enumerate(lines):
        d.text((x + 20, y + 54 + i * 28), ln, font=F_B, fill=DARK)
    return (x, y, w, h)


def arrow(p1, p2, label=None, color=LINE, label_dy=-26):
    d.line((p1, p2), fill=color, width=4)
    import math
    ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    for s in (-0.45, 0.45):
        d.line((p2, (p2[0] - 18 * math.cos(ang + s), p2[1] - 18 * math.sin(ang + s))), fill=color, width=4)
    if label:
        mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
        tw = d.textlength(label, font=F_S)
        d.rectangle((mx - tw / 2 - 6, my + label_dy - 2, mx + tw / 2 + 6, my + label_dy + 22), fill="white")
        d.text((mx - tw / 2, my + label_dy), label, font=F_S, fill="#4B5563")


d.rectangle((0,0,W,94),fill="#102844")
logo = Image.open(OUT.parent.parent / "brand" / "ardi-light.png").convert("RGBA")
logo.thumbnail((157, 46), Image.Resampling.LANCZOS)
img.paste(logo, (48, 24), logo)
d.text((228,22),"/    Növbə təhvili",font=F_T,fill="white")
d.text((1260,37),"Koordinator + 8 subagent     ·     Streamlit + SQLite",font=F_S,fill="white")
rows = [
    [("01   İşçi girişi", ["Rol, sahə və növbə yoxlanılır", "İşçi mətn və ya səs daxil edir", "Qaralama işçiyə məxsusdur"]),
     ("Listener", ["Səsi Gemini mətnə çevirir", "Lüğət avadanlıq adlarına kömək edir", "İşçi mətni redaktə edir"]),
     ("Koordinator", ["Yeni qeyd və əlavə cavab → Extractor", "Tarixçə haqqında sual → Q&A", "Marşrutu tətbiq seçir"]),
     ("Q&A", ["İcazəli tarixçədən ən çox 24 bənd", "Mənbə kodları yoxlanılır", "İstinad yoxdursa cavab verilmir"])],
    [("02   Extractor", ["Avadanlıq, status və təhlükəsizlik", "JSON sxemi yoxlanılır", "Bənd kodu bazada ayrılır"]),
     ("Analitik", ["Açıq və son bəndləri müqayisə edir", "Təkrarlanan problemi göstərir", "Prioriteti qaydalar tənzimləyir"]),
     ("Checker", ["Boşluqları tətbiq müəyyən edir", "Sİ sualları formalaşdırır", "İki raunda qədər dəqiqləşdirmə"]),
     ("Auditor", ["İlkin qeyd və çıxarılmış faktlar", "Təsdiq, qeyri-müəyyənlik və ya", "mənbəsiz iddia qeyd edilir"])],
    [("03   İşçinin yoxlaması", ["Əvvəlki məsələ həll olunub?", "Bağlanma üçün işçi təsdiqi lazımdır", "Digər açıq bəndlər saxlanılır"]),
     ("Writer", ["Sİ xülasə hazırlayır", "Tətbiq sənədi və xəbərdarlığı qurur", "PDF, CSV, JSON və Markdown"]),
     ("Brifinq", ["Açıq məsələlər və son nəticələr", "İşçi vacib bəndləri təsdiqləyir", "Qəbul bir dəfə qeydə alınır"]),
     ("Sİ monitorinqi", ["Giriş və çıxış siqnalları", "Model marşrutu və emal müddəti", "12 və ya 52 etiketli nümunə"])],
]
for r,row in enumerate(rows):
    y=145+r*240
    for c,(title,lines) in enumerate(row):
        x=48+c*438
        box(x,y,392,181,title,lines,fill=("#E8F1FF" if c==0 else "#F1F5F9"),title_color=BLUE if c==0 else DARK)
        if c<3 and not (r==1 and c==2) and not (r==2 and c==2):
            arrow((x+396,y+92),(x+433,y+92))
    if r==1:
        arrow((240,y+185),(240,y+232),color=BLUE)
arrow((1120,330),(245,380),color=BLUE)
d.text((55,839),"Checker, Auditor və Writer xülasəsi paralel işləyə bilər. Dəqiqləşdirilmiş qeyd yenidən Extractor-a göndərilir.",font=F_B,fill=DARK)
box(48,905,826,158,"history.db",["Növbələr, bəndlər, qaralamalar və qəbul təsdiqləri", "Bənd kodları və bağlanma keçidləri tranzaksiyada yoxlanılır"],fill="#E6F4EA")
box(924,905,830,158,"operations.db",["Hesablar, rollar, növbə cədvəli və avadanlıq lüğəti", "Əməliyyat jurnalı, monitorinq parametrləri və sınaqlar"],fill="#E6F4EA")
img.save(OUT)
