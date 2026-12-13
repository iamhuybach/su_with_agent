---
name: ak-context-slicer
description: >-
  Use this skill whenever inspecting files larger than 20 KB (.ipynb notebooks, large .sql DDL/MERGE scripts,
  .md specs, .py modules, or .java controllers) to extract exact cells or symbols without wasting context tokens.
---

# Token-Surgical Context Slicer (`ak toc` / `ak show`)

## Commands
1. **List structural anchors (`toc`)**:
```powershell
python -m agent_kit toc path/to/notebook.ipynb
python -m agent_kit toc path/to/schema.sql
python -m agent_kit toc path/to/Controller.java
```

2. **Read surgical slice (`show`)**:
- Markdown / Python / SQL / Java by heading, symbol prefix, line range, or regex:
```powershell
python -m agent_kit show path/to/spec.md "2. Data"
python -m agent_kit show path/to/service.py MyClass
python -m agent_kit show path/to/schema.sql "CREATE TABLE"
python -m agent_kit show path/to/file.py L40-L95
```
- Jupyter / Fabric Notebooks (`.ipynb`) by cell range, cell ID, function definition, or regex:
```powershell
python -m agent_kit show path/to/nb.ipynb cell:0-2
python -m agent_kit show path/to/nb.ipynb def:transform_batch
python -m agent_kit show path/to/nb.ipynb grep:MERGE
```
