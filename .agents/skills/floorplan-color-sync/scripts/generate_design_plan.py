"""Generate high-resolution 2D architectural design presentation floor plans from vector as-built PDFs."""
import os
import re
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pypdf
import pypdfium2 as pdfium

def generate_design_plan(
    src_pdf: str,
    output_dir: str,
    building: str = "CHTM",
    level: str = "4B",
    gross_area_m2: float = 531.69,
    scale: float = 4.0,
):
    os.makedirs(output_dir, exist_ok=True)
    reader = pypdf.PdfReader(src_pdf)
    page = reader.pages[0]
    props = page.get("/Resources", {}).get("/Properties", {})
    mapping = {k: v.get_object().get("/Name") for k, v in props.items()}

    unwanted = {
        "GRID", "GRIDLINE", "BORDER PAPER SIZE",
        "TBLK-MARGIN", "TBLK-TEXT", "TBLK-DIVIDERS", "A-TTLB-MNR2",
        "TBLK-MINOR LABEL", "TBLK-MAJOR LABEL", "A-TEXT"
    }

    stream = page["/Contents"]
    data = stream.get_data().decode("latin1")
    pos_oc = data.find("/OC")
    color_header = data[:pos_oc] if pos_oc != -1 else ""
    cad_part = data[pos_oc:] if pos_oc != -1 else data

    def repl(m):
        oc_tag = m.group(1)
        name = mapping.get(oc_tag, "")
        content = m.group(2)
        if name in unwanted:
            return "% removed " + name
        if name == "0":
            if "/Xop1 Do" in content or "39684" in content or "27004" in content:
                return "% border/logo"
            if len(content) > 2000:
                return "% dims"
            if "811.056 Tf" in content:
                return "% title"
        return m.group(0)

    clean_cad = re.sub(r"/OC\s+(/oc\d+)\s+BDC(.*?)EMC", repl, cad_part, flags=re.DOTALL)
    stream.set_data((color_header + clean_cad).encode("latin1"))

    writer = pypdf.PdfWriter()
    writer.add_page(page)
    temp_pdf = os.path.join(output_dir, f"_temp_clean_{building}_{level}.pdf")
    with open(temp_pdf, "wb") as f:
        writer.write(f)

    doc = pdfium.PdfDocument(temp_pdf)
    bmp = doc[0].render(scale=scale)
    full_img = np.array(bmp.to_pil())

    h, w = full_img.shape[:2]
    gray = cv2.cvtColor(full_img, cv2.COLOR_RGB2GRAY)
    mask = gray < 245
    mask[int(h * 0.85):, int(w * 0.85):] = False
    mask[:, int(w * 0.72):] = False
    ys, xs = np.nonzero(mask)

    pad = 60
    y0, y1 = max(0, ys.min() - pad), min(h, ys.max() + pad)
    x0, x1 = max(0, xs.min() - pad), min(w, xs.max() + pad)
    plan_crop = Image.fromarray(full_img[y0:y1, x0:x1])

    clean_plan_path = os.path.join(output_dir, f"{building}_{level}_Design_Floor_Plan_Clean.png")
    plan_crop.save(clean_plan_path)

    if os.path.exists(temp_pdf):
        os.remove(temp_pdf)

    return clean_plan_path
