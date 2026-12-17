# Installation

Run these commands in a terminal:

```bash
git clone https://github.com/Omer-Sut/Dorado_Automataion_API.git
cd Dorado_Automataion_API
```

## Windows

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m dorado_gui.main
```

## Linux

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m dorado_gui.main
```

## macOS

In Terminal, use Python 3.10 or newer:

```bash
python3 --version
python3 -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m dorado_gui.main
```

These instructions have not yet been tested on macOS. Install analysis tools
compatible with your Mac separately, as listed below.

To reopen the GUI, run the last command from the project folder.

## Analysis tools

NanoTel requires R and the [R packages listed here](packaging/R_DEPENDENCIES.md).
Install external tools separately and make them available in PATH:

- **Basecalling:** Dorado and a compatible model.
- **Mapping:** minimap2, samtools and a reference FASTA.
- **BAM input:** samtools.
- **Methylation:** modkit, when requested.

Set references and the Dorado model folder in **App settings**, then select the
profile, input, output and analysis steps in **Pipeline Setup**.

## Update

Close the GUI, run `git pull --ff-only` in the project folder, then repeat the
`pip install -e .` command for your operating system.
