# Extra format test fixtures

- `sample_line.dwg` — downloaded from LibreDWG test data
  (`test/test-data/2000/Line.dwg`), used only to verify that the bundled
  MIT/Apache-2.0 `cadkit` reader can open a real AutoCAD 2000 DWG drawing.
  Source: https://github.com/LibreDWG/libredwg (test data).
- `sample.psb` — downloaded from psd-tools test data
  (`tests/psd_files/2layers.psb`), used only to verify PSB header/probe/composite
  loading through psd-tools. Source: https://github.com/psd-tools/psd-tools
- The SVG/DXF/HEIC/AVIF/TGA/DDS/JP2/PDF fixtures are generated at test time
  by `tests/test_extra_formats.py`; no external files are needed for them.

- `sample_plan.dxf` — synthetic plan from the cadkit sample files
  (`site/public/samples/cadkit-sample-plan.dxf`, MIT OR Apache-2.0), used to
  check DXF viewing alongside the tiny generated DXF in the rendering tests.
