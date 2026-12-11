"""Drive the official v5.0.1 app's update buttons in a clean GitHub-hosted Mac account."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import plistlib
import sqlite3
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
OLD = '5.0.1'
OLD_SHA = '893d4ec3367f8bed4553a67328d7dbadf0ef6fb56b858525fff99e742c8e04fc'


def run(probe):
    home = Path.home()
    work = Path('/Users/Shared/itm-published-update-check')
    work.mkdir()
    support = home / 'Library/Application Support'
    state = support / 'io.github.eric-hou1997.itm'
    old_settings = support / 'IMDb Tech Manager'
    engine = support / 'tmm-imdb-tech'
    assert all(not path.exists() for path in (state, old_settings, engine)), 'Requires fresh runner account'
    archive = work / 'previous.zip'
    version = json.loads((ROOT / 'rewrite/package.json').read_text())['version']
    (work / 'expected-version').write_text(version)
    base = 'https://github.com/Eric-Hou1997/IMDb-Tech-Manager/releases/download'
    subprocess.run(['curl','-fsSL','--retry','3','-o',str(archive),f'{base}/v{OLD}/ITM-v{OLD}-MacOS-AArch64-APP.zip'],check=True)
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==OLD_SHA
    subprocess.run(['ditto','-x','-k',str(archive),str(work)],check=True)
    app = work / 'IMDb Tech Manager.app'
    plist = Path('Contents/Info.plist')
    assert plistlib.loads((app/plist).read_bytes())['CFBundleShortVersionString']==OLD
    subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
    media = work / '电影 Movies'
    media.mkdir()
    source = media / 'movie.nfo'
    baseline = b'\xef\xbb\xbf<movie><title>Preserve during update</title></movie>\r\n'
    source.write_bytes(baseline)
    old_settings.mkdir()
    engine.mkdir()
    (old_settings/'settings.json').write_text(json.dumps({'language':'zh-CN','auto_mode_on_app_start':False,'auto_mode_on_app_start_configured':True}))
    (engine/'config.json').write_text(json.dumps({'roots':[str(media)],'library_roots':{'movies':[str(media)],'tv':[]},'ai':{'enabled':False}}))
    if probe:
        (work/'probe-only').touch()
    project = ROOT/'tools/rewrite/macos-update-ui'
    subprocess.run(['xcodegen','generate'],cwd=project,check=True)
    command = ['xcodebuild','test','-project','PublishedUpdate.xcodeproj','-scheme','PublishedUpdate','-destination','platform=macOS,arch=arm64','-parallel-testing-enabled','NO','-derivedDataPath',str(work/'build')]
    db_path=state/'workspace.sqlite'
    seen = set()
    with subprocess.Popen(command,cwd=project) as task:
        while task.poll() is None:
            if db_path.exists():
                try:
                    with sqlite3.connect(db_path.as_uri()+'?mode=ro',uri=True) as db:
                        row=db.execute("SELECT body FROM preferences WHERE key='update-state'").fetchone()
                        if row:
                            record=json.loads(row[0]);phase=record['phase']
                            if phase not in seen:
                                print('Published updater:',phase,record.get('error'),flush=True)
                                seen.add(phase)
                            if not probe and phase=='verified' and record['version'].lstrip('v')==version:
                                (work/'verified').touch()
                except sqlite3.OperationalError:
                    pass
            time.sleep(.3)
        assert task.returncode==0, 'Native UI test failed'
    assert source.read_bytes()==baseline
    if probe:
        assert 'up-to-date' in seen
        return
    assert 'verified' in seen
    backup,=(state/'updates').glob('*-database.sqlite')
    for db in [backup,db_path]:
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
            config=json.loads(conn.execute('SELECT body FROM configuration WHERE id=1').fetchone()[0])
            assert config['locale']=='zh-CN' and any(r['path']==str(media) for r in config['roots'])
    previous,=work.glob('.application-update-*/previous')
    assert plistlib.loads((previous/plist).read_bytes())['CFBundleShortVersionString']==OLD
    for bundle in [previous,app]:
        subprocess.run(['codesign','--verify','--deep','--strict',str(bundle)],check=True)
    print(f'Stock v{OLD} UI downloaded and installed v{version} directly. Restart health, previous bundle, database snapshot, library root, language and unchanged NFO verified.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--probe',action='store_true')
    if (os.environ.get('RUNNER_ENVIRONMENT'),platform.system(),platform.machine())!=('github-hosted','Darwin','arm64'):
        raise SystemExit('Use a disposable GitHub-hosted Apple Silicon runner')
    run(parser.parse_args().probe)
