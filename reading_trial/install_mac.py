"""Install the per-user Mac worker after its initial reviewed import."""
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import subprocess
import sys


LABEL = 'com.sknitterinstance.reader-anki'
STATE = Path.home() / 'Library/Application Support/JP Reader/Reading'


def main():
    os.umask(0o077)
    agent = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    node = shutil.which('node')
    entry = Path(__file__).resolve().with_name('auto_deck.py')
    if sys.platform != 'darwin' or not node or not (STATE / 'lexicon.sqlite3').is_file():
        raise SystemExit('Install on the Mac after building the private word index.')
    db = sqlite3.connect((STATE / 'ledger.sqlite3').as_uri() + '?mode=ro', uri=True)
    if not db.execute("SELECT 1 FROM settings WHERE name='initialized'").fetchone():
        raise SystemExit('Initialize the private ledger before installing.')
    db.close()
    env = {'PATH': str(Path(node).parent)+':/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'en_US.UTF-8'}
    agent.parent.mkdir(exist_ok=True, parents=True)
    with agent.open('xb') as f:
        plistlib.dump(dict(Label=LABEL, ProgramArguments=[sys.executable, '-B', str(entry), '--apply'],
                           EnvironmentVariables=env, RunAtLoad=True, StartInterval=300,
                           ProcessType='Background', LowPriorityIO=True, Nice=10,
                           ThrottleInterval=60), f)
    subprocess.run(['/bin/launchctl','bootstrap','gui/'+str(os.getuid()),str(agent)], check=True)


if __name__ == '__main__':
    main()
