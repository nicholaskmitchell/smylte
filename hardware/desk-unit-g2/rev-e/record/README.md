# The Rev E record

`../index.html` (the record) and `../hardware-tests.md` (the hardware test list) are generated. Do not edit them by
hand: edit `template.html` or `build_record.py` here, then rebuild.

## Rebuild

From `hardware/desk-unit-g2/rev-e/`, with any Python 3 (the backend venv or the CAD venv; it needs only the
standard library):

    python3 record/build_record.py

Rebuild whenever any of its inputs changes:

- `record/template.html`: the page, with `{{NAME}}` placeholders;
- `viewer/parts.json`: the model, embedded as is;
- `report.json`: the numbers in the byline, the ledgers, the bed-size table and the fastener rows, and
  `design_checks.fallback_f` and `design_checks.dupont_comb` for the Fallback F and P7 numbers;
- `screen/today-half-1bit.png`: the panel's screen in the viewer, embedded as a data URI. It must be 800 × 480.

The build is deterministic: the same inputs give the same bytes.

If `screen/today-half-1bit.png` is missing, the build stops with an error. For testing only,
`--allow-missing-screen` builds the page with Rev D's drawn sample screen instead. Do not publish that build.

## One source each

- § IV's colour rows and the viewer's colour pills both come from `FINISHES` in `build_record.py`, in the same order.
- § VII and `hardware-tests.md` both come from `TESTS` in `build_record.py`.
