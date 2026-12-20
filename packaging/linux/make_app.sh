#!/usr/bin/env bash
# Create application-menu and desktop shortcuts after installing the GUI.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
PYTHON="$REPO_DIR/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  echo "Not found: $PYTHON. Install the GUI first (INSTALL.md, step 2)." >&2
  exit 1
fi
"$PYTHON" - "$REPO_DIR" <<'PYTHON'
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

repo = Path(sys.argv[1])
data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
app = data / 'telomere-analyzer'
applications = data / 'applications'
app.mkdir(parents=True, exist_ok=True)
applications.mkdir(parents=True, exist_ok=True)
icon = app / 'AppIcon.png'
shutil.copyfile(repo / 'packaging/macos/AppIcon.png', icon)
launcher = app / 'launch.sh'
log = state / 'telomere-analyzer/gui.log'
# Shell quoting preserves spaces and shell characters in installation paths.
launcher.write_text('#!/usr/bin/env bash\nset -e\n'
                    + 'export PATH=' + shlex.quote(os.environ['PATH']) + '\n'
                    + 'mkdir -p ' + shlex.quote(str(log.parent)) + '\n'
                    + 'cd ' + shlex.quote(str(repo)) + '\n'
                    + 'exec ' + shlex.quote(str(repo / '.venv/bin/python'))
                    + ' -m dorado_gui.main >>' + shlex.quote(str(log)) + ' 2>&1\n',
                    encoding='utf-8')
launcher.chmod(0o755)

def desktop_value(value):
    # Desktop-entry string escaping is separate from shell escaping.
    return str(value).replace('\\', '\\\\').replace('\n', r'\n').replace('\r', r'\r').replace('\t', r'\t')

exec_path = str(launcher).replace('%', '%%')
for char in ('\\', '"', '`', '$'):
    exec_path = exec_path.replace(char, '\\' + char)
entry = ('[Desktop Entry]\nType=Application\nName=Telomere Analyzer\n'
         'Comment=Analyze telomere sequencing results\n'
         + 'Exec=' + desktop_value('"' + exec_path + '"') + '\n'
         + 'Icon=' + desktop_value(icon) + '\n'
         + 'Terminal=false\nCategories=Science;Biology;\nStartupNotify=true\n')
menu = applications / 'telomere-analyzer.desktop'
menu.write_text(entry, encoding='utf-8')
menu.chmod(0o755)
print('Application menu:', menu)
# Respect localized desktop folders; do not create a Desktop on headless machines.
try:
    desktop_path = subprocess.check_output(['xdg-user-dir', 'DESKTOP'], text=True).strip()
    desktop = Path(desktop_path) if desktop_path else None
except (FileNotFoundError, subprocess.CalledProcessError):
    desktop = Path.home() / 'Desktop'
if desktop is not None and desktop.is_absolute() and desktop.is_dir() and desktop != Path.home():
    shortcut = desktop / menu.name
    shortcut.write_text(entry, encoding='utf-8')
    shortcut.chmod(0o755)
    print('Desktop shortcut:', shortcut)
    print('If prompted, right-click the shortcut and choose Allow Launching.')
print('GUI log:', log)
PYTHON
