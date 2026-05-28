# Extract Figures from a PDF Paper

This small project extracts likely figures from an academic paper PDF and saves
each figure as a separate cropped file. It is currently tuned for
`omnimanip.pdf`, where the PDF contains useful drawing-frame rectangles around
the figures.

The main script is `extract_figures.py`.

## Setup

Create and activate a virtual environment, then install the dependency:

```bash
pip install -r requirements.txt
```

The script uses PyMuPDF (`pymupdf`) to inspect PDF text, drawing rectangles, and
page geometry.

## Basic Usage

Extract figures from the paper:

```bash
python extract_figures.py omnimanip.pdf -o figures
```

By default, the script writes both cropped PDF files and PNG previews. It also
writes a `manifest.json` file containing the detected caption, page number, crop
coordinates, and output paths.

## Output Formats

Write only PDFs:

```bash
python extract_figures.py omnimanip.pdf -o figures_pdf --format pdf
```

Write only PNG previews:

```bash
python extract_figures.py omnimanip.pdf -o figures_png --format png
```

Write both PDFs and PNG previews:

```bash
python extract_figures.py omnimanip.pdf -o figures --format both
```

## Useful Options

Process only selected pages:

```bash
python extract_figures.py omnimanip.pdf -o figures_pages --pages 3,7-8
```

Include captions in the crops:

```bash
python extract_figures.py omnimanip.pdf -o figures_with_captions --include-caption
```

Change the PNG preview resolution:

```bash
python extract_figures.py omnimanip.pdf -o figures_hi_res --dpi 300
```

Run detection without writing figure files:

```bash
python extract_figures.py omnimanip.pdf -o figures_dryrun --dry-run
```

## Manual Crops

If automatic detection fails for a paper, create a manual crop CSV template:

```bash
python extract_figures.py omnimanip.pdf --write-manual-template manual_crops.csv
```

Edit the CSV coordinates, then run:

```bash
python extract_figures.py omnimanip.pdf -o figures_manual --manual-csv manual_crops.csv
```

Manual crop coordinates use PDF page coordinates: `x0`, `y0`, `x1`, `y1`, with
pages numbered starting at 1.

## How Detection Works

The script looks for figure captions such as `Figure 1` or `Fig. 1`. For each
caption, it determines the relevant page column, finds drawing rectangles above
the caption, and uses the largest plausible drawing frame as the figure crop.

This works well for `omnimanip.pdf` because its figures are surrounded by clean
drawing-frame rectangles. If another paper does not expose such frames, the
script falls back to a broader caption-based crop.
