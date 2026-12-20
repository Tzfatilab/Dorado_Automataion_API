# Installation

Installing has four parts:

1. Get Python 3.10 or newer.
2. Download this repository and install the GUI.
3. Install the external analysis tools (R, Dorado, samtools, minimap2, modkit).
4. Point the GUI at your Dorado models and reference genomes.

The first download is large: the repository is about 250 MB, and the GUI
library (PySide6) is several hundred MB more. On a slow connection each step can
take several minutes with no visible progress. Let it finish.

## 1. Python 3.10 or newer

Check which version you have:

```bash
python3 --version
```

Version numbers are compared part by part, so 3.13 is newer than 3.9. Anything
from 3.10 upward works.

**On macOS the built-in `python3` is often 3.9, which is too old.** Use one of
these instead:

- **Miniforge or Conda** (common on bioinformatics machines): check
  `~/miniforge3/bin/python --version`. If it is 3.10 or newer, use
  `~/miniforge3/bin/python` in place of `python3` in step 2.
- **Homebrew:** `brew install python@3.13`, then use `python3.13`.
- **python.org:** download the macOS installer from https://www.python.org/downloads/.

## 2. Download and install the GUI

```bash
git clone https://github.com/Tzfatilab/Dorado_Automataion_API.git
cd Dorado_Automataion_API
```

The commands below create a `.venv` folder inside the project, a private
virtual environment that holds the GUI's Python packages (PySide6, Plotly,
openpyxl, reportlab). It keeps them apart from any other Python or Conda setup
on the machine. Nothing is installed system-wide.

### macOS

Tested on an Apple Silicon Mac with Miniforge Python 3.13. Replace `python3`
with the Python from step 1 if your default one is older than 3.10.

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -e .
./.venv/bin/telomere-analyzer
```

### Linux

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -e .
./.venv/bin/telomere-analyzer
```

### Windows

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\telomere-analyzer.exe
```

If pip ends with `Successfully installed ... PySide6 ...`, the GUI is installed.
`python -m dorado_gui.main`, run with the `.venv` Python from the project
folder, also starts it.

### Opening the GUI again later

The launcher works from any folder. On macOS and Linux run:

```bash
~/Dorado_Automataion_API/.venv/bin/telomere-analyzer
```

Adjust the path if you cloned the repository elsewhere. A warning on startup
about a missing `Consolas` font is harmless.

### macOS: app icon for double-click launching

To start the GUI from an icon instead of Terminal, first install the analysis
tools (step 3). Then, from the project folder, in a Terminal where `dorado`,
`samtools`, `minimap2` and `Rscript` work, run:

```bash
bash packaging/macos/make_app.sh
```

This creates **Telomere Analyzer.app** in `~/Applications`, with a shortcut on
the Desktop. It uses the chromosome icon in `packaging/macos/`. Spotlight finds
it by name, and while it is running you can right-click its Dock icon and
choose **Options → Keep in Dock**.

Apps opened from Finder do not see the Terminal `PATH`, so the script saves your
current `PATH` into the app. Rerun the script if you install or move tools, or
move the project folder. GUI messages go to
`~/Library/Logs/telomere-analyzer.log`.

### Linux: app icon for double-click launching

After installation, from the project folder run this in a terminal where your
analysis tools work:

```bash
bash packaging/linux/make_app.sh
```

This adds **Telomere Analyzer** to the application menu and, when a desktop
folder is available, creates a desktop shortcut with the chromosome icon.
If prompted, right-click the shortcut and select **Allow Launching**.
Messages are saved to `~/.local/state/telomere-analyzer/gui.log` (or under
`XDG_STATE_HOME` when set). The launcher captures the terminal's `PATH`.
Rerun the script after moving the project or changing tool locations.

### Windows: app icon for double-click launching

After installation, from the project folder run in PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\windows\make_app.ps1
```

This creates **Telomere Analyzer** shortcuts on the Desktop and in the Start
menu, using the chromosome icon. The GUI opens without a terminal window.
Run the script in an environment where your analysis tools work; it saves that
`PATH` for the shortcut. Rerun it after moving the project or changing tool
locations. The execution-policy option applies only to this command.

## 3. Analysis tools

The GUI calls these programs. They must be installed separately and available
in `PATH`:

| Tool | Needed for |
| --- | --- |
| R / Rscript | NanoTel analysis (always) |
| Dorado and a compatible model | Basecalling and demultiplexing POD5 input |
| samtools | BAM input and mapping |
| minimap2 | Mapping to a reference |
| modkit | Methylation pileup, only when requested |

Check what is already available:

```bash
which Rscript dorado samtools minimap2 modkit
```

Each missing tool prints nothing, or prints a "not found" message.

### R packages

The full list is in [R dependencies](packaging/R_DEPENDENCIES.md). The workflow
does not download R packages while it runs, so install them first. This command
installs only what is missing:

```bash
Rscript -e '
cran <- c("optparse","conflicted","dplyr","readr","purrr","stringr","ggplot2",
          "future","logr","testit","survival","jsonlite","plotly","htmltools",
          "shiny","htmlwidgets","RColorBrewer","tidyr","gridExtra","fuzzyjoin","readxl")
bioc <- c("BiocGenerics","S4Vectors","IRanges","Biostrings")
repos <- "https://cloud.r-project.org"
miss <- setdiff(cran, rownames(installed.packages()))
if (length(miss)) install.packages(miss, repos = repos)
if (!requireNamespace("BiocManager", quietly = TRUE)) install.packages("BiocManager", repos = repos)
miss <- setdiff(bioc, rownames(installed.packages()))
if (length(miss)) BiocManager::install(miss, update = FALSE, ask = FALSE)
cat("Still missing:", setdiff(c(cran, bioc), rownames(installed.packages())), "\n")'
```

The last line should print `Still missing:` with nothing after it.

### Other tools

- **Dorado:** download the build for your platform from Oxford Nanopore's
  [Dorado page](https://github.com/nanoporetech/dorado), unpack it, and add its
  `bin` folder to `PATH`, for example on macOS
  `export PATH="/Applications/dorado-1.4.0-osx-arm64/bin:$PATH"` in `~/.zshrc`.
  Download the basecalling model separately.
- **samtools and minimap2:** `brew install samtools minimap2` on macOS, or
  `conda install -c bioconda samtools minimap2`.
- **modkit:** `conda install -c bioconda ont-modkit`, or a release from
  https://github.com/nanoporetech/modkit.

## 4. First-time setup in the GUI

Dorado models and reference FASTA files are not included. In the GUI:

1. Open **Settings & Configuration → App settings**.
2. Set the Dorado model folder, the reference genomes and the default output
   folder, then click **Save app settings**.
3. On **Pipeline Setup**, choose the profile, input, output and analysis steps.

## Update

Close the GUI, then from the project folder run:

```bash
git pull --ff-only
./.venv/bin/python -m pip install -e .
```

On Windows, use `.\.venv\Scripts\python.exe` for the second command.
