#!/usr/bin/env python3
"""Extract likely figures from an academic paper PDF.

The default strategy finds figure captions such as "Fig. 1" or "Figure 2",
then crops the page region above each caption into its own PDF. PNG previews
are also written so the output can be inspected quickly.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - exercised before dependencies exist
    print(
        "Missing dependency: pymupdf\n"
        "Install it with: python3 -m pip install -r requirements.txt",
        file=sys.stderr,
    )
    raise SystemExit(2)


CAPTION_RE = re.compile(
    r"^\s*(?:fig(?:ure)?\.?)\s*([0-9]+[A-Za-z]?)(?:[\s:.\-]|$)",
    re.IGNORECASE,
)


@dataclass
class FigureCrop:
    label: str
    page_index: int
    caption: str
    caption_bbox: fitz.Rect
    crop: fitz.Rect


def clean_text(text: str) -> str:
    return " ".join(text.split())


def block_text(block: dict) -> str:
    parts: list[str] = []
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            parts.append(span.get("text", ""))
    return clean_text(" ".join(parts))


def iter_text_blocks(page: fitz.Page) -> Iterable[tuple[fitz.Rect, str]]:
    page_dict = page.get_text("dict")
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        text = block_text(block)
        if text:
            yield fitz.Rect(block["bbox"]), text


def find_caption_blocks(page: fitz.Page) -> list[tuple[str, fitz.Rect, str]]:
    captions: list[tuple[str, fitz.Rect, str]] = []
    for bbox, text in iter_text_blocks(page):
        match = CAPTION_RE.match(text)
        if not match:
            continue
        captions.append((f"fig_{match.group(1)}", bbox, text))
    captions.sort(key=lambda item: (item[1].y0, item[1].x0))
    return captions


def rect_from_csv_row(row: dict[str, str], page_rect: fitz.Rect) -> fitz.Rect:
    values = [float(row[key]) for key in ("x0", "y0", "x1", "y1")]
    rect = fitz.Rect(values)
    return rect & page_rect


def load_manual_crops(path: Path, doc: fitz.Document) -> list[FigureCrop]:
    crops: list[FigureCrop] = []
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"page", "x0", "y0", "x1", "y1"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"manual CSV is missing columns: {', '.join(sorted(missing))}")

        for index, row in enumerate(reader, start=1):
            page_number = int(row["page"])
            if page_number < 1 or page_number > len(doc):
                raise ValueError(f"row {index}: page {page_number} is outside the PDF")

            page = doc[page_number - 1]
            label = clean_text(row.get("label") or f"manual_{index}")
            caption = clean_text(row.get("caption") or "")
            crop = rect_from_csv_row(row, page.rect)
            crops.append(
                FigureCrop(
                    label=safe_label(label),
                    page_index=page_number - 1,
                    caption=caption,
                    caption_bbox=fitz.Rect(),
                    crop=crop,
                )
            )
    return crops


def safe_label(label: str) -> str:
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label.strip())
    return label.strip("_") or "figure"


def expand(rect: fitz.Rect, amount: float, bounds: fitz.Rect) -> fitz.Rect:
    return fitz.Rect(
        rect.x0 - amount,
        rect.y0 - amount,
        rect.x1 + amount,
        rect.y1 + amount,
    ) & bounds


def horizontal_overlap(a: fitz.Rect, b: fitz.Rect) -> float:
    return max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))


def visual_rects(page: fitz.Page) -> list[fitz.Rect]:
    rects: list[fitz.Rect] = []

    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") == 1:
            rect = fitz.Rect(block["bbox"])
            if rect.width > 8 and rect.height > 8:
                rects.append(rect)

    for drawing in page.get_drawings():
        rect = fitz.Rect(drawing["rect"])
        if rect.width > 8 and rect.height > 8:
            rects.append(rect)

    return rects


def caption_column_bounds(
    caption_bbox: fitz.Rect,
    all_caption_bboxes: list[fitz.Rect],
    page_rect: fitz.Rect,
    margin: float,
) -> tuple[float, float]:
    same_row = [
        bbox
        for bbox in all_caption_bboxes
        if abs(bbox.y0 - caption_bbox.y0) <= 18 and bbox != caption_bbox
    ]
    left = page_rect.x0 + margin
    right = page_rect.x1 - margin

    for bbox in same_row:
        if bbox.x1 <= caption_bbox.x0:
            left = max(left, (bbox.x1 + caption_bbox.x0) / 2)
        elif bbox.x0 >= caption_bbox.x1:
            right = min(right, (caption_bbox.x1 + bbox.x0) / 2)

    return left, right


def visual_crop_above_caption(
    page: fitz.Page,
    caption_bbox: fitz.Rect,
    all_caption_bboxes: list[fitz.Rect],
    margin: float,
) -> Optional[fitz.Rect]:
    page_rect = page.rect
    left_bound, right_bound = caption_column_bounds(
        caption_bbox=caption_bbox,
        all_caption_bboxes=all_caption_bboxes,
        page_rect=page_rect,
        margin=margin,
    )
    column = fitz.Rect(left_bound, page_rect.y0, right_bound, caption_bbox.y0)

    candidates: list[fitz.Rect] = []
    for rect in visual_rects(page):
        if rect.y0 >= caption_bbox.y0 or rect.y1 < page_rect.y0 + margin:
            continue
        if horizontal_overlap(rect, column) < min(rect.width, column.width) * 0.2:
            continue
        clipped = rect & column
        if clipped.width > 8 and clipped.height > 8:
            candidates.append(clipped)

    if not candidates:
        return None

    candidates.sort(key=lambda rect: rect.y1, reverse=True)
    selected = [candidates[0]]
    group = fitz.Rect(candidates[0])
    max_vertical_gap = 36

    for rect in candidates[1:]:
        if group.y0 - rect.y1 <= max_vertical_gap:
            selected.append(rect)
            group |= rect

    crop = fitz.Rect(selected[0])
    for rect in selected[1:]:
        crop |= rect

    return expand(crop, margin / 2, page_rect)


def choose_crop_above_caption(
    page: fitz.Page,
    caption_bbox: fitz.Rect,
    all_caption_bboxes: list[fitz.Rect],
    previous_caption_bbox: Optional[fitz.Rect],
    margin: float,
    include_caption: bool,
) -> fitz.Rect:
    """Return a page-coordinate crop for the visual above a caption."""

    page_rect = page.rect
    visual_crop = visual_crop_above_caption(
        page=page,
        caption_bbox=caption_bbox,
        all_caption_bboxes=all_caption_bboxes,
        margin=margin,
    )
    if visual_crop is not None:
        if include_caption:
            visual_crop |= caption_bbox
        return visual_crop & page_rect

    text_blocks = [
        bbox
        for bbox, text in iter_text_blocks(page)
        if not (bbox == caption_bbox or CAPTION_RE.match(text))
    ]

    left = page_rect.x0 + margin
    right = page_rect.x1 - margin
    top_limit = page_rect.y0 + margin
    if previous_caption_bbox is not None:
        top_limit = max(top_limit, previous_caption_bbox.y1 + margin)

    bottom_limit = caption_bbox.y1 if include_caption else caption_bbox.y0 - margin / 2

    # Pull the top edge down if there is body text above the figure area.
    blockers = [
        bbox
        for bbox in text_blocks
        if bbox.y1 < caption_bbox.y0 and bbox.y1 > top_limit and bbox.x1 > left and bbox.x0 < right
    ]
    if blockers:
        top_limit = max(bbox.y1 for bbox in blockers) + margin

    crop = fitz.Rect(left, top_limit, right, bottom_limit)

    # If the heuristic over-tightens, fall back to the larger region above caption.
    if crop.height < 40:
        crop = fitz.Rect(left, page_rect.y0 + margin, right, bottom_limit)

    return crop & page_rect


def detect_caption_crops(
    doc: fitz.Document,
    margin: float,
    include_caption: bool,
    page_numbers: Optional[set[int]],
) -> list[FigureCrop]:
    crops: list[FigureCrop] = []
    for page_index, page in enumerate(doc):
        if page_numbers and page_index + 1 not in page_numbers:
            continue

        captions = find_caption_blocks(page)
        caption_bboxes = [caption_bbox for _, caption_bbox, _ in captions]
        previous: Optional[fitz.Rect] = None
        for label, caption_bbox, caption in captions:
            crop = choose_crop_above_caption(
                page=page,
                caption_bbox=caption_bbox,
                all_caption_bboxes=caption_bboxes,
                previous_caption_bbox=previous,
                margin=margin,
                include_caption=include_caption,
            )
            previous = caption_bbox
            if crop.is_empty or crop.width < 20 or crop.height < 20:
                continue
            crops.append(
                FigureCrop(
                    label=safe_label(label),
                    page_index=page_index,
                    caption=caption,
                    caption_bbox=caption_bbox,
                    crop=crop,
                )
            )
    return crops


def unique_output_path(out_dir: Path, stem: str, suffix: str) -> Path:
    path = out_dir / f"{stem}{suffix}"
    if not path.exists():
        return path
    counter = 2
    while True:
        path = out_dir / f"{stem}_{counter}{suffix}"
        if not path.exists():
            return path
        counter += 1


def save_crop_pdf(doc: fitz.Document, figure: FigureCrop, path: Path) -> None:
    page = doc[figure.page_index]
    out = fitz.open()
    new_page = out.new_page(width=figure.crop.width, height=figure.crop.height)
    new_page.show_pdf_page(new_page.rect, doc, figure.page_index, clip=figure.crop)
    out.save(path)
    out.close()


def save_crop_png(doc: fitz.Document, figure: FigureCrop, path: Path, dpi: int) -> None:
    page = doc[figure.page_index]
    pix = page.get_pixmap(clip=figure.crop, dpi=dpi, alpha=False)
    pix.save(path)


def parse_pages(value: Optional[str]) -> Optional[set[int]]:
    if not value:
        return None
    pages: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = [int(piece) for piece in part.split("-", 1)]
            pages.update(range(start, end + 1))
        else:
            pages.add(int(part))
    return pages


def write_manual_template(path: Path) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["label", "page", "x0", "y0", "x1", "y1", "caption"])
        writer.writerow(["fig_1", "1", "50", "80", "550", "420", "Optional caption text"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract likely figures from a PDF paper as cropped PDF files."
    )
    parser.add_argument("pdf", type=Path, help="Input paper PDF")
    parser.add_argument("-o", "--out-dir", type=Path, default=Path("figures"))
    parser.add_argument("--dpi", type=int, default=200, help="PNG preview resolution")
    parser.add_argument(
        "--format",
        choices=("pdf", "png", "both"),
        default="both",
        help="Output format for each crop",
    )
    parser.add_argument(
        "--include-caption",
        action="store_true",
        help="Include the detected caption in each crop",
    )
    parser.add_argument(
        "--margin",
        type=float,
        default=12.0,
        help="Crop margin in PDF points",
    )
    parser.add_argument(
        "--pages",
        help="Only process these 1-based pages, e.g. '2,4-6'",
    )
    parser.add_argument(
        "--manual-csv",
        type=Path,
        help="CSV with label,page,x0,y0,x1,y1,caption columns for manual crops",
    )
    parser.add_argument(
        "--write-manual-template",
        type=Path,
        help="Write a manual crop CSV template and exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Detect crops and write only the manifest",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.write_manual_template:
        write_manual_template(args.write_manual_template)
        print(f"Wrote template: {args.write_manual_template}")
        return 0

    if not args.pdf.exists():
        parser.error(f"PDF not found: {args.pdf}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(args.pdf)
    page_numbers = parse_pages(args.pages)

    if args.manual_csv:
        figures = load_manual_crops(args.manual_csv, doc)
    else:
        figures = detect_caption_crops(
            doc=doc,
            margin=args.margin,
            include_caption=args.include_caption,
            page_numbers=page_numbers,
        )

    manifest: list[dict[str, object]] = []
    for index, figure in enumerate(figures, start=1):
        stem = f"{index:02d}_{figure.label}_p{figure.page_index + 1}"
        entry: dict[str, object] = {
            "label": figure.label,
            "page": figure.page_index + 1,
            "caption": figure.caption,
            "crop": [round(value, 2) for value in figure.crop],
        }

        if not args.dry_run and args.format in {"pdf", "both"}:
            pdf_path = unique_output_path(args.out_dir, stem, ".pdf")
            save_crop_pdf(doc, figure, pdf_path)
            entry["pdf"] = str(pdf_path)

        if not args.dry_run and args.format in {"png", "both"}:
            png_path = unique_output_path(args.out_dir, stem, ".png")
            save_crop_png(doc, figure, png_path, dpi=args.dpi)
            entry["png"] = str(png_path)

        manifest.append(entry)

    manifest_path = args.out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"Detected {len(figures)} figure crop(s).")
    print(f"Wrote manifest: {manifest_path}")
    if not figures:
        print("No captions were found. Try --manual-csv with a crop template.")

    doc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
