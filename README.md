# 996 Diagnostic Studio: ME7.2 forum package

This folder has a Windows program, the Python source for that program, and
ME7.2 engine mappings.

## Files

- `996 Diagnostic Studio.exe`: Windows program. It runs without Python.
- `src/` and `desktop.py`: source for the desktop program.
- `mappings/ME72-mappings.csv`: 261 ME7.2 definition rows. See
  [the mapping guide](mappings/README.md) for each column.
- `src/diagnostic_studio/resources/me72.json`: the data file that the program
  reads. It has 89 measurements and 150 fault descriptions.
- `mappings/porsche-master-mappings`: ECU/DME codes for all generations of 911

## Use the program

Run `996 Diagnostic Studio.exe`. Select **Demo** to see test data without a
car or adapter. For a car, use an OBDLink SX/EX USB adapter. The program accepts
DME type `996US02`. It reads and saves the data version without an exact match.
Other data versions still need checks against real car responses.
The program reads seven measurement blocks, DME information, and faults.
It can save sessions and export CSV data. It cannot clear faults or change
DME data. Six of the seven measurement block decoders still need checks
against real car responses.


## Run the source

Use Python 3.11 or later on Windows. In this folder, run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
.\.venv\Scripts\python.exe desktop.py
```

To make a new `.exe`, install `.[build]` and run `build.ps1`. The script puts
the new file in `dist/`.
