# PilotMD

[![Download Latest Release](https://img.shields.io/github/v/release/jankammerath/PilotMD?label=Download%20PRC%20%26%20PDB&style=for-the-badge&color=2ea44f)](https://github.com/jankammerath/PilotMD/releases/latest)
![Palm OS 2.0+](https://img.shields.io/badge/Palm%20OS-2.0%2B-333333?style=for-the-badge)

A Palm Pilot (min. Palm OS 2.0) app compiled to `PilotMD.prc` that renders Markdown documents, paired with a desktop Python CLI that compiles Markdown files from `markdown/` into `PilotMD-Docs.pdb`.

## Screenshots

| Launcher | Document List |
| :---: | :---: |
| ![PilotMD in Launcher](screenshots/app_home.png) | ![Markdown Document List](screenshots/md_list.png) |

| Markdown View 1 | Markdown View 2 | Markdown View 3 |
| :---: | :---: | :---: |
| ![Markdown View 1](screenshots/md_view1.png) | ![Markdown View 2](screenshots/md_view2.png) | ![Markdown View 3](screenshots/md_view3.png) |

## Project Structure

- `src/pilotmd.c` — Palm OS 2.0+ C application (document list, Markdown block/inline renderer, scrollbar, hardware PageUp/PageDown & tap paging)
- `src/pilotmd.rcp`, `src/pilotmd_rsc.h`, `src/pilotmd.def` — PilRC UI resources and PRC definition (Creator ID: `PlMD`)
- `cli/pilotmd.py` — Zero-dependency Python 3 companion CLI that parses Markdown into a binary Palm OS PDB (`PilotMD-Docs`, Type: `DATA`, Creator: `PlMD`)
- `make-pdb.sh` — Compiles `markdown/*.md` (including local images scaled to <=160px 1-bit dithered bitmaps) into `PilotMD-Docs.pdb`
- `make-prc.sh` — Compiles the Palm OS app into `PilotMD.prc` (uses local `prc-tools` or falls back to Docker)
- `import-wikipedia.sh` / `cli/import_wikipedia.py` — Imports a Wikipedia URL to Markdown (including article images)
- `markdown/` — Put your `.md` files (and referenced images) here (subdirectories supported)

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

Start Docker Desktop and run:

```bash
./make-prc.sh
```

`make-prc.sh` uses local `prc-tools` (`m68k-palmos-gcc`, `pilrc`, `build-prc`) if installed, or automatically falls back to Docker (`knickish/palm_docker:latest` with `--platform linux/amd64`, which runs on Apple Silicon via Rosetta/emulation).

> Note: `jichu4n/palm-os/prc-tools` on Homebrew targets Intel macOS (`i686-apple-darwin`) and does not build natively on Apple Silicon — use Docker on M-series Macs.

### 3. Import a Wikipedia Article

```bash
./import-wikipedia.sh https://en.wikipedia.org/wiki/PalmPilot
./make-pdb.sh
```

Downloads the article and its images into `markdown/` and `markdown/images/<slug>/`. Images referenced in Markdown (`![caption](path)`) are automatically scaled down to max `160px` width (preserving aspect ratio) and Floyd-Steinberg dithered to 1-bit monochrome bitmaps in `PilotMD-Docs.pdb`.

### 4. Sync to Palm Pilot / Emulator

Install both `PilotMD.prc` and `PilotMD-Docs.pdb` via HotSync, `pilot-xfer`, or a Palm OS emulator (e.g. CloudPilot, POSE, Mu).

## Creating a Release

Push a version tag to trigger the GitHub Actions release workflow (`.github/workflows/release.yml`), which builds and attaches both `PilotMD.prc` and `PilotMD-Docs.pdb` to a GitHub Release:

```bash
git tag v1.0.0 && git push origin v1.0.0
```
