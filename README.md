# PilotMD

A Palm Pilot (min. Palm OS 2.0) app compiled to `PilotMD.prc` that renders Markdown documents, paired with a desktop Python CLI that compiles Markdown files from `markdown/` into `PilotMD-Docs.pdb`.

## Project Structure

- `src/pilotmd.c` — Palm OS 2.0+ C application (document list, Markdown block/inline renderer, scrollbar, hardware PageUp/PageDown & tap paging)
- `src/pilotmd.rcp`, `src/pilotmd_rsc.h`, `src/pilotmd.def` — PilRC UI resources and PRC definition (Creator ID: `PlMD`)
- `cli/pilotmd.py` — Zero-dependency Python 3 companion CLI that parses Markdown into a binary Palm OS PDB (`PilotMD-Docs`, Type: `DATA`, Creator: `PlMD`)
- `make-pdb.sh` — Compiles `markdown/*.md` into `PilotMD-Docs.pdb`
- `make-prc.sh` — Compiles the Palm OS app into `PilotMD.prc` (uses local `prc-tools` or falls back to Docker)
- `markdown/` — Put your `.md` files here (subdirectories supported)

## Usage

### 1. Build the Markdown PDB (`PilotMD-Docs.pdb`)

```bash
./make-pdb.sh
```

Optional arguments:

```bash
./make-pdb.sh [input_dir] [output_pdb] [db_name]
```

Inspect a generated PDB:

```bash
python3 cli/pilotmd.py --inspect PilotMD-Docs.pdb
```

### 2. Build the Palm OS App (`PilotMD.prc`)

Install the Palm OS toolchain natively on macOS via Homebrew:

```bash
brew tap jichu4n/palm-os
brew install prc-tools pilrc palm-os-sdk
```

Or have Docker Desktop running (the script falls back to `knickish/palm_docker:latest`), then run:

```bash
./make-prc.sh
```

### 3. Sync to Palm Pilot / Emulator

Install both `PilotMD.prc` and `PilotMD-Docs.pdb` via HotSync, `pilot-xfer`, or a Palm OS emulator (e.g. CloudPilot, POSE, Mu).
