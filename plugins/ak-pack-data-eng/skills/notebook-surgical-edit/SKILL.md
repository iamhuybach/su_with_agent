---
name: notebook-surgical-edit
description: >-
  Use this skill when inspecting or modifying Jupyter / Microsoft Fabric / Databricks .ipynb notebooks
  to slice individual cells cleanly and verify JSON & cell metadata integrity after edits.
---

# Surgical Notebook Inspection & Verification

1. **Map cells without reading raw JSON**:
```powershell
python -m agent_kit toc path/to/notebook.ipynb
```
2. **Read target cells only** (noting exact `json=L<start>-L<end>` lines for `edit_file`):
```powershell
python -m agent_kit show path/to/notebook.ipynb cell:3-5
python -m agent_kit show path/to/notebook.ipynb def:build_gold_frame
```
3. **Validate notebook JSON & cell schema immediately after editing**:
```powershell
python -m agent_kit verify --files path/to/notebook.ipynb
```
